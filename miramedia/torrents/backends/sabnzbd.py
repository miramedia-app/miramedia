import logging
from typing import Any

from miramedia.config import MiraMediaConfig
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.torrents.backends.abstract_download_client import (
    AbstractDownloadClient,
)
from miramedia.torrents.backends.sabnzbd_http import (
    SabnzbdApiError,
    SabnzbdHttpClient,
    SabnzbdNoJobError,
)
from miramedia.torrents.parsing import usenet_release_key
from miramedia.torrents.paths import torrent_title_path_component
from miramedia.torrents.schemas import Torrent, TorrentClientAddResult, TorrentStatus

log = logging.getLogger(__name__)


class SabnzbdDownloadClient(AbstractDownloadClient):
    name = "sabnzbd"

    DOWNLOADING_STATE = (
        "Downloading",
        "Queued",
        "Paused",
        "Extracting",
        "Moving",
        "Running",
    )
    FINISHED_STATE = ("Completed",)
    ERROR_STATE = ("Failed",)
    UNKNOWN_STATE = ("Unknown",)

    def __init__(self) -> None:
        self.config = MiraMediaConfig().torrents.sabnzbd
        check_integration_target(self.config.host)
        self.client = SabnzbdHttpClient(
            host=self.config.host,
            port=self.config.port,
            api_key=self.config.api_key,
            base_path=self.config.base_path,
            verify_tls=self.config.verify_tls,
        )

    def close(self) -> None:
        self.client.close()

    def check_connection(self) -> None:
        """Probe SABnzbd; raises on failure. Closes nothing — client is reusable."""
        self.client.version()

    def find_job(self, torrent: Torrent) -> Torrent | None:
        slots = self.client.get_downloads(nzo_ids=torrent.hash)["queue"].get(
            "slots", []
        )
        row = next((s for s in slots if s.get("nzo_id") == torrent.hash), None)
        if row is None:
            row = self._history_slot(torrent.hash)
        if row is None:
            return None
        status = (
            TorrentStatus.paused
            if row.get("status") == "Paused"
            else TorrentStatus.downloading
        )
        return torrent.model_copy(update={"status": status})

    def download_torrent(
        self, indexer_result: IndexerQueryResult
    ) -> TorrentClientAddResult:
        """
        Add a NZB/torrent to SABnzbd and return the torrent object.

        :param indexer_result: The indexer query result of the NZB file to download.
        :return: The torrent object with calculated hash and initial status.
        """
        # SABnzbd names the job folder after this value.
        job_name = torrent_title_path_component(indexer_result.title)
        try:
            if indexer_result.nzb is not None:
                response = self.client.add_file(
                    content=indexer_result.nzb, nzbname=job_name
                )
            else:
                response = self.client.add_uri(
                    url=str(indexer_result.download_url), nzbname=job_name
                )
            if response["status"] is not True:
                msg = "SABnzbd did not confirm the add."
                raise RuntimeError(msg)  # noqa: TRY301

            nzo_ids = response.get("nzo_ids") or []
            if not nzo_ids or not str(nzo_ids[0]).strip():
                msg = "SABnzbd accepted the NZB but returned no nzo_id"
                raise RuntimeError(msg)  # noqa: TRY301

            # ``Torrent.hash`` stores the opaque SABnzbd nzo_id for API round-trips.
            nzo_id = str(nzo_ids[0])

            # Create and return torrent object
            torrent = Torrent(
                status=TorrentStatus.unknown,
                title=indexer_result.title,
                quality=indexer_result.quality,
                hash=nzo_id,
                usenet=True,
                release_key=usenet_release_key(
                    indexer_result.title, indexer_result.size
                ),
            )

        except SabnzbdNoJobError:
            from miramedia.torrents.recovery import ClientRejectedError

            msg = "SABnzbd refused the NZB."
            raise ClientRejectedError(msg) from None
        except Exception as exc:
            log.error("SABnzbd add failed (%s)", type(exc).__name__)  # noqa: TRY400 — client errors can include the NZB URL
            raise

        # Preserve the accepted job ID even when this separate poll times out.
        try:
            (
                torrent.status,
                torrent.progress,
                torrent.num_peers,
                torrent.num_seeds,
                torrent.download_speed,
            ) = self.get_torrent_status(torrent)
        except Exception as exc:  # noqa: BLE001 — the ordinary poller can retry
            log.warning("SABnzbd initial status unavailable (%s)", type(exc).__name__)

        return TorrentClientAddResult(torrent=torrent, created_in_client=True)

    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        """
        Remove a torrent from the SABnzbd queue, or from its history.

        :param torrent: The torrent to remove.
        :param delete_data: Whether to delete the downloaded files. SABnzbd keeps
            the files of a completed job.
        :raises SabnzbdApiError: If SABnzbd refuses the delete or keeps the job.
        """
        try:
            try:
                self.client.delete_job(nzo_id=torrent.hash, delete_files=delete_data)
            except SabnzbdNoJobError:
                # A job leaves the queue when its download ends.
                self._remove_from_history(torrent.hash, delete_data)
        except Exception:
            log.exception("Failed to remove torrent %s", torrent.title)
            raise

    def _remove_from_history(self, nzo_id: str, delete_data: bool) -> None:
        self.client.delete_history_job(nzo_id=nzo_id, delete_files=delete_data)
        slot = self._history_slot(nzo_id)
        if slot is not None:
            msg = (
                f"SABnzbd kept job {nzo_id} (status {slot.get('status')!r}). "
                "It can still be in post-processing."
            )
            raise SabnzbdApiError(msg)

    def pause_torrent(self, torrent: Torrent) -> None:
        """
        Pause a torrent in SABnzbd.

        :param torrent: The torrent to pause.
        """
        try:
            self.client.pause_job(nzo_id=torrent.hash)
        except Exception:
            log.exception("Failed to pause torrent %s", torrent.title)
            raise

    def resume_torrent(self, torrent: Torrent) -> None:
        """
        Resume a paused torrent in SABnzbd.

        :param torrent: The torrent to resume.
        """
        try:
            self.client.resume_job(nzo_id=torrent.hash)
        except Exception:
            log.exception("Failed to resume torrent %s", torrent.title)
            raise

    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        """
        Get the status and progress of a specific download from SABnzbd.

        :param torrent: The torrent to get the status of.
        :return: A tuple of (status, progress, num_peers, num_seeds, download_speed_bytes).
        """
        response = self.client.get_downloads(nzo_ids=torrent.hash)
        queue = response["queue"]
        slots = queue.get("slots", [])
        slot = next((s for s in slots if s.get("nzo_id") == torrent.hash), None)

        if slot is not None:
            mapped_status = self._map_status(slot.get("status", "Unknown"))
            try:
                progress = round(float(slot.get("percentage", 0)), 1)
            except (ValueError, TypeError):
                progress = 0.0
            try:
                dl_speed = int(float(queue.get("kbpersec", 0)) * 1024)
            except (ValueError, TypeError):
                dl_speed = 0
        else:
            mapped_status = self._status_from_history(torrent.hash)
            progress = 0.0
            dl_speed = 0

        if mapped_status == TorrentStatus.finished:
            progress = 100.0
            dl_speed = 0
        return mapped_status, progress, 0, 0, dl_speed

    def _history_slot(self, nzo_id: str) -> dict[str, Any] | None:
        response = self.client.history(nzo_ids=nzo_id)
        slots = response.get("history", {}).get("slots", [])
        return next((s for s in slots if s.get("nzo_id") == nzo_id), None)

    def _status_from_history(self, nzo_id: str) -> TorrentStatus:
        try:
            slot = self._history_slot(nzo_id)
            if slot is None:
                return TorrentStatus.unknown
            return self._map_status(slot.get("status", "Unknown"))
        except Exception:
            log.exception("Failed to fetch SABnzbd history for %s", nzo_id)
            return TorrentStatus.unknown

    def _map_status(self, sabnzbd_status: str) -> TorrentStatus:
        """
        Map SABnzbd status to TorrentStatus.

        :param sabnzbd_status: The status from SABnzbd.
        :return: The corresponding TorrentStatus.
        """
        if sabnzbd_status in self.DOWNLOADING_STATE:
            return TorrentStatus.downloading
        if sabnzbd_status in self.FINISHED_STATE:
            return TorrentStatus.finished
        if sabnzbd_status in self.ERROR_STATE:
            return TorrentStatus.error
        return TorrentStatus.unknown
