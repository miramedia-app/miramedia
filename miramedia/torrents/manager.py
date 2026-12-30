import logging
import threading
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.config import MiraMediaConfig
from miramedia.exceptions import DownloadClientNotConfiguredError
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.backends.abstract_download_client import (
    AbstractDownloadClient,
)

if TYPE_CHECKING:
    from miramedia.torrents.inspection import TorrentFile
from miramedia.torrents.backends.native import NativeDownloadClient
from miramedia.torrents.backends.qbittorrent import QbittorrentDownloadClient
from miramedia.torrents.backends.sabnzbd import SabnzbdDownloadClient
from miramedia.torrents.backends.transmission import (
    TransmissionDownloadClient,
)
from miramedia.torrents.schemas import Torrent, TorrentClientAddResult, TorrentStatus

log = logging.getLogger(__name__)


class DownloadClientType(Enum):
    """Types of download clients supported"""

    TORRENT = "torrent"
    USENET = "usenet"


class DownloadManager:
    """
    Manages download clients and routes downloads to the appropriate client
    based on the content type (torrent vs usenet).
    Only one torrent client and one usenet client are active at a time.
    """

    def __init__(self) -> None:
        self._torrent_client: AbstractDownloadClient | None = None
        self._usenet_client: AbstractDownloadClient | None = None
        self.config = MiraMediaConfig().torrents
        self._initialize_clients()

    def _initialize_clients(self) -> None:
        """Initialize and register the default download clients"""

        # Initialize torrent clients (prioritize qBittorrent, fallback to Transmission)
        if self.config.qbittorrent.enabled:
            try:
                self._torrent_client = QbittorrentDownloadClient()
            except Exception:
                log.exception("Failed to initialize qBittorrent client")

        # If qBittorrent is not available or failed, try Transmission
        if self._torrent_client is None and self.config.transmission.enabled:
            try:
                self._torrent_client = TransmissionDownloadClient()
            except Exception:
                log.exception("Failed to initialize Transmission client")

        # If no external torrent client available, try native client
        if self._torrent_client is None and self.config.native.enabled:
            try:
                self._torrent_client = NativeDownloadClient()
            except Exception:
                log.exception("Failed to initialize native torrent client")

        if not isinstance(self._torrent_client, NativeDownloadClient):
            NativeDownloadClient.stop()

        # Initialize SABnzbd client for usenet
        if self.config.sabnzbd.enabled:
            try:
                self._usenet_client = SabnzbdDownloadClient()
            except Exception:
                log.exception("Failed to initialize SABnzbd client")

        active_clients = []
        if self._torrent_client:
            active_clients.append(f"torrent ({self._torrent_client.name})")
        if self._usenet_client:
            active_clients.append(f"usenet ({self._usenet_client.name})")

    def close(self) -> None:
        for client in (self._torrent_client, self._usenet_client):
            if client is not None:
                try:
                    client.close()
                except Exception:
                    log.exception("Failed to close download client %s", client.name)

    def _get_appropriate_client(
        self, indexer_result: IndexerQueryResult | Torrent
    ) -> AbstractDownloadClient:
        """
        Select the appropriate download client based on the indexer result

        :param indexer_result: The indexer query result to determine client type
        :return: The appropriate download client
        :raises DownloadClientNotConfiguredError: If no suitable client is available
        """
        # Use the usenet flag from the indexer result to determine the client type
        if indexer_result.usenet:
            if not self._usenet_client:
                msg = "Usenet releases need SABnzbd. Turn it on and check its settings."
                raise DownloadClientNotConfiguredError(msg)
            return self._usenet_client
        if not self._torrent_client:
            msg = "No torrent client is on. Turn one on and check its settings."
            raise DownloadClientNotConfiguredError(msg)
        return self._torrent_client

    def client_identity(self, result: IndexerQueryResult | Torrent) -> str:
        """Distinguish endpoints without storing a URL, username or credential."""
        from miramedia.torrents.recovery import fingerprint

        client = self._get_appropriate_client(result)
        cfg = getattr(self.config, client.name)
        endpoint = cfg.model_dump(
            include={
                "host",
                "port",
                "base_path",
                "path",
                "https_enabled",
                "username",
                "category_name",
                "category_save_path",
            }
        )
        return f"{client.name}:{fingerprint(endpoint)}"

    def find_job(self, torrent: Torrent) -> Torrent | None:
        return self._get_appropriate_client(torrent).find_job(torrent)

    def download(self, indexer_result: IndexerQueryResult) -> TorrentClientAddResult:
        """
        Download content using the appropriate client

        :param indexer_result: The indexer query result to download
        :return: Client add outcome (torrent plus whether the client created it)
        """
        log.info("Processing download request for: %s", indexer_result.title)

        client = self._get_appropriate_client(indexer_result)
        return client.download_torrent(indexer_result)

    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        """
        Remove a torrent using the appropriate client

        :param torrent: The torrent to remove
        :param delete_data: Whether to delete the downloaded data
        """
        log.info("Removing torrent: %s", torrent.title)

        client = self._get_appropriate_client(torrent)
        client.remove_torrent(torrent, delete_data)

    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        """
        Get the status and progress of a torrent using the appropriate client

        :param torrent: The torrent to get status for
        :return: A tuple of (status, progress, num_peers, num_seeds, download_speed_bytes)
        """
        client = self._get_appropriate_client(torrent)
        return client.get_torrent_status(torrent)

    def get_torrent_statuses_bulk(
        self, torrents: list[Torrent]
    ) -> dict[str, tuple[TorrentStatus, float, int, int, int]]:
        """Batch live-status lookup for a torrent list using the torrent client."""
        if not torrents:
            return {}
        client = self._get_appropriate_client(torrents[0])
        return client.get_torrent_statuses_bulk(torrents)

    def pause_torrent(self, torrent: Torrent) -> None:
        """
        Pause a torrent using the appropriate client

        :param torrent: The torrent to pause
        """
        log.debug("Pausing torrent: %s", torrent.title)

        client = self._get_appropriate_client(torrent)
        client.pause_torrent(torrent)

    def resume_torrent(self, torrent: Torrent) -> None:
        """
        Resume a torrent using the appropriate client

        :param torrent: The torrent to resume
        """
        log.debug("Resuming torrent: %s", torrent.title)

        client = self._get_appropriate_client(torrent)
        client.resume_torrent(torrent)

    def get_torrent_files(self, torrent: Torrent) -> "list[TorrentFile] | None":
        """Return the file list known to the download client, or None."""
        client = self._get_appropriate_client(torrent)
        return client.get_torrent_files(torrent)

    def skip_files(self, torrent: Torrent, paths: set[Path]) -> None:
        """Tell the client not to download these files of the torrent."""
        self._get_appropriate_client(torrent).skip_files(torrent, paths)


_manager_lock = threading.Lock()
_manager: DownloadManager | None = None


def get_download_manager() -> DownloadManager:
    """Process-level lazily-initialized DownloadManager (thread-safe)."""
    global _manager
    if _manager is None:
        with _manager_lock:
            if _manager is None:
                _manager = DownloadManager()
    return _manager


def reset_download_manager() -> None:
    """Close and drop the singleton; next access rebuilds from current config.

    Called after runtime settings edits to the [torrents] section and from
    test fixtures.
    """
    global _manager
    with _manager_lock:
        if _manager is not None:
            _manager.close()
            _manager = None
