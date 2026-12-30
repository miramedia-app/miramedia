from abc import ABC, abstractmethod
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from miramedia.exceptions import UnsafeTorrentTitleError
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.torrents.schemas import Torrent, TorrentClientAddResult, TorrentStatus

if TYPE_CHECKING:
    from miramedia.torrents.inspection import TorrentFile


@contextmanager
def before_client_add() -> Generator[None]:
    """Only wrap preparation. Once an add starts, a failure may mean a lost reply."""
    from miramedia.torrents.recovery import ClientRejectedError

    try:
        yield
    except UnsafeTorrentTitleError:
        raise
    except Exception as exc:  # noqa: BLE001 — no add was sent, regardless of the client error
        msg = f"Could not prepare the download ({type(exc).__name__})."
        raise ClientRejectedError(msg) from None


class AbstractDownloadClient(ABC):
    """
    Abstract base class for download clients.
    Defines the interface that all download clients must implement.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @abstractmethod
    def download_torrent(
        self, indexer_result: IndexerQueryResult
    ) -> TorrentClientAddResult:
        """
        Add a torrent to the download client and return the torrent object.

        :param indexer_result: The indexer query result of the torrent file to download.
        :return: The torrent object with calculated hash and initial status.
        """

    @abstractmethod
    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        """
        Remove a torrent from the download client.

        :param torrent: The torrent to remove.
        :param delete_data: Whether to delete the downloaded data.
        """

    @abstractmethod
    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        """
        Get the status and download progress of a specific torrent.

        :param torrent: The torrent to get the status of.
        :return: A tuple of (status, progress, num_peers, num_seeds, download_speed_bytes).
        """

    def find_job(self, torrent: Torrent) -> Torrent | None:  # noqa: ARG002
        """Return positive identity evidence only. No support means manual review."""
        return None

    def get_torrent_statuses_bulk(
        self, torrents: list[Torrent]
    ) -> dict[str, tuple[TorrentStatus, float, int, int, int]]:
        """Return live status tuples keyed by info hash.

        Backends with a cheap batch path override this; the default loops
        ``get_torrent_status`` per torrent.
        """
        return {torrent.hash: self.get_torrent_status(torrent) for torrent in torrents}

    @abstractmethod
    def pause_torrent(self, torrent: Torrent) -> None:
        """
        Pause a torrent download.

        :param torrent: The torrent to pause.
        """

    @abstractmethod
    def resume_torrent(self, torrent: Torrent) -> None:
        """
        Resume a torrent download.

        :param torrent: The torrent to resume.
        """

    def get_torrent_files(self, torrent: Torrent) -> "list[TorrentFile] | None":  # noqa: ARG002 — abstract interface method, overridden by subclasses
        """Return the files the client has discovered for this torrent.

        Returns ``None`` when the file list is not yet known — e.g. a magnet
        whose swarm metadata hasn't arrived. Each entry pairs the relative
        file path with the file's size in bytes (``0`` when the backend
        can't report a size). The default implementation returns ``None`` so
        backends without a file-listing API stay backward-compatible.
        """
        return None

    def skip_files(self, torrent: Torrent, paths: set[Path]) -> None:
        """Do not download these files of the torrent.

        ``paths`` holds paths from :meth:`get_torrent_files`. A client without a
        file selection raises ``NotImplementedError``.
        """
        msg = f"{self.name} has no file selection"
        raise NotImplementedError(msg)

    def close(self) -> None:  # noqa: B027 — optional override; default is no-op
        """Release transport resources held by this client."""

    def check_connection(self) -> None:  # noqa: B027 — optional override; default is no-op
        """Probe backend reachability; raises on failure."""
