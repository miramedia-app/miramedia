import logging
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

import transmission_rpc

from miramedia.config import MiraMediaConfig
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.torrents.backends.abstract_download_client import (
    AbstractDownloadClient,
    before_client_add,
)
from miramedia.torrents.inspection import load_torrent
from miramedia.torrents.paths import (
    torrent_dir_under_root,
    torrent_title_path_component,
)
from miramedia.torrents.schemas import Torrent, TorrentClientAddResult, TorrentStatus

if TYPE_CHECKING:
    from miramedia.torrents.inspection import TorrentFile

log = logging.getLogger(__name__)

_LOCAL_ERROR = 3


class TransmissionDownloadClient(AbstractDownloadClient):
    name = "transmission"

    # Transmission status mappings
    STATUS_MAPPING = MappingProxyType(
        {
            "stopped": TorrentStatus.unknown,
            "check pending": TorrentStatus.downloading,
            "checking": TorrentStatus.downloading,
            "download pending": TorrentStatus.downloading,
            "downloading": TorrentStatus.downloading,
            "seed pending": TorrentStatus.finished,
            "seeding": TorrentStatus.finished,
        }
    )

    def __init__(self) -> None:
        self.config = MiraMediaConfig().torrents.transmission
        check_integration_target(self.config.host)
        self._client = transmission_rpc.Client(
            host=self.config.host,
            port=self.config.port,
            username=self.config.username,
            password=self.config.password,
            protocol="https" if self.config.https_enabled else "http",
            path=self.config.path,
        )

    def check_connection(self) -> None:
        self._client.session_stats()

    def find_job(self, torrent: Torrent) -> Torrent | None:
        try:
            job = self._client.get_torrent(torrent.hash)
        except KeyError:
            return None
        if job.hash_string.lower() != torrent.hash:
            return None
        status = (
            TorrentStatus.paused
            if job.status == "stopped"
            else TorrentStatus.downloading
        )
        return torrent.model_copy(update={"status": status})

    def download_torrent(
        self, indexer_result: IndexerQueryResult
    ) -> TorrentClientAddResult:
        """
        Add a torrent to the Transmission client and return the torrent object.

        :param indexer_result: The indexer query result of the torrent file to download.
        :return: The torrent object with calculated hash and initial status.
        """
        with before_client_add():
            torrent_title_path_component(indexer_result.title)
            source = load_torrent(indexer_result)
            torrent_hash = source.info_hash
            download_dir = torrent_dir_under_root(
                MiraMediaConfig().misc.effective_completed_path, indexer_result.title
            )
            try:
                self._client.get_torrent(torrent_hash)
            except KeyError:
                created_in_client = True
            else:
                created_in_client = False

        if created_in_client:
            self._client.add_torrent(
                torrent=source.content or source.magnet or "",
                download_dir=str(download_dir),
            )
            log.info("Added torrent to Transmission: %s", indexer_result.title)
        else:
            log.info("Reusing torrent in Transmission: %s", indexer_result.title)

        torrent = Torrent(
            status=TorrentStatus.unknown,
            title=indexer_result.title,
            quality=indexer_result.quality,
            hash=torrent_hash,
            usenet=False,
        )

        try:
            (
                torrent.status,
                torrent.progress,
                torrent.num_peers,
                torrent.num_seeds,
                torrent.download_speed,
            ) = self.get_torrent_status(torrent)
        except Exception:
            # The torrent is in the client. The next status refresh reads it.
            log.warning("No status yet for %s", torrent.title, exc_info=True)

        return TorrentClientAddResult(
            torrent=torrent, created_in_client=created_in_client
        )

    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        """
        Remove a torrent from the Transmission client.

        :param torrent: The torrent to remove.
        :param delete_data: Whether to delete the downloaded data.
        """

        try:
            self._client.remove_torrent(torrent.hash, delete_data=delete_data)
        except Exception:
            log.exception("Failed to remove torrent")
            raise

    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        """
        Get the status and progress of a specific torrent.

        :param torrent: The torrent to get the status of.
        :return: A tuple of (status, progress, num_peers, num_seeds, download_speed_bytes).
        """

        try:
            transmission_torrent = self._client.get_torrent(torrent.hash)
        except KeyError:
            log.warning("Torrent not found in Transmission: %s", torrent.hash)
            return TorrentStatus.unknown, 0.0, 0, 0, 0

        status = self.STATUS_MAPPING.get(
            transmission_torrent.status, TorrentStatus.unknown
        )
        progress = round(transmission_torrent.progress, 1)
        num_peers = transmission_torrent.peers_connected
        num_seeds = transmission_torrent.peers_sending_to_us
        dl_speed = transmission_torrent.rate_download

        if transmission_torrent.status == "stopped" and progress >= 100:
            status = TorrentStatus.finished

        # 1 and 2 are messages of a tracker. Only 3 stops the download.
        if transmission_torrent.error == _LOCAL_ERROR:
            status = TorrentStatus.error
            log.warning(
                "Torrent %s has error status: %s",
                torrent.title,
                transmission_torrent.error_string,
            )

        return status, progress, num_peers, num_seeds, dl_speed

    def pause_torrent(self, torrent: Torrent) -> None:
        """
        Pause a torrent download.

        :param torrent: The torrent to pause.
        """
        try:
            self._client.stop_torrent(torrent.hash)
            log.debug("Successfully paused torrent: %s", torrent.title)

        except Exception:
            log.exception("Failed to pause torrent")
            raise

    def resume_torrent(self, torrent: Torrent) -> None:
        """
        Resume a torrent download.

        :param torrent: The torrent to resume.
        """
        try:
            self._client.start_torrent(torrent.hash)
            log.debug("Successfully resumed torrent: %s", torrent.title)

        except Exception:
            log.exception("Failed to resume torrent")
            raise

    def get_torrent_files(self, torrent: Torrent) -> "list[TorrentFile] | None":
        from miramedia.torrents.inspection import TorrentFile

        try:
            transmission_torrent = self._client.get_torrent(torrent.hash)
        except Exception:
            log.debug(
                "Transmission get_torrent lookup failed for %s",
                torrent.hash,
                exc_info=True,
            )
            return None
        try:
            files = transmission_torrent.get_files()
        except Exception:
            log.debug("Transmission files() failed for %s", torrent.hash, exc_info=True)
            return None
        if not files:
            return None
        out: list[TorrentFile] = []
        for f in files:
            name = getattr(f, "name", None)
            if not name:
                continue
            try:
                size = int(getattr(f, "size", 0) or 0)
            except (TypeError, ValueError):
                size = 0
            out.append(TorrentFile(path=Path(name), size=size))
        return out or None

    def skip_files(self, torrent: Torrent, paths: set[Path]) -> None:
        files = self._client.get_torrent(torrent.hash).get_files()
        unwanted = [i for i, f in enumerate(files) if Path(f.name) in paths]
        # An empty list means "all files" in this API.
        if unwanted:
            self._client.change_torrent(torrent.hash, files_unwanted=unwanted)
