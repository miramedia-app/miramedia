import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import qbittorrentapi
from qbittorrentapi import Conflict409Error

from miramedia.config import MiraMediaConfig
from miramedia.indexers.schemas import IndexerQueryResult
from miramedia.notifications.destination_policy import check_integration_target
from miramedia.torrents.backends.abstract_download_client import (
    AbstractDownloadClient,
    before_client_add,
)
from miramedia.torrents.inspection import load_torrent
from miramedia.torrents.paths import torrent_title_path_component
from miramedia.torrents.schemas import Torrent, TorrentClientAddResult, TorrentStatus

if TYPE_CHECKING:
    from requests import Response

    from miramedia.torrents.inspection import TorrentFile

log = logging.getLogger(__name__)


def _refuse_redirect(response: "Response", **_kwargs: object) -> None:
    """Stop a redirect, which could send the login form to another host.

    The library accepts an empty redirect answer as a login, so this must raise.
    HEAD is exempt: the library uses it to find the scheme, without a credential.
    """
    if response.request.method != "HEAD" and 300 <= response.status_code < 400:
        msg = (
            f"qBittorrent answered with redirect {response.status_code}; "
            "set the host and port to its final address"
        )
        raise qbittorrentapi.APIConnectionError(msg, response=response)


class QbittorrentDownloadClient(AbstractDownloadClient):
    name = "qbittorrent"

    DOWNLOADING_STATE = (
        "allocating",
        "downloading",
        "metaDL",
        "pausedDL",
        "queuedDL",
        "stalledDL",
        "checkingDL",
        "forcedDL",
        "moving",
        "stoppedDL",
        "forcedMetaDL",
        "metaDL",
    )
    FINISHED_STATE = (
        "uploading",
        "pausedUP",
        "queuedUP",
        "stalledUP",
        "checkingUP",
        "forcedUP",
        "stoppedUP",
    )
    ERROR_STATE = ("missingFiles", "error", "checkingResumeData")
    UNKNOWN_STATE = ("unknown",)

    def __init__(self) -> None:
        self.config = MiraMediaConfig().torrents.qbittorrent
        check_integration_target(self.config.host)
        self.api_client = qbittorrentapi.Client(
            host=self.config.host,
            port=self.config.port,
            password=self.config.password,
            username=self.config.username,
            REQUESTS_ARGS={"hooks": {"response": _refuse_redirect}},
            FORCE_SCHEME_FROM_HOST=True,
        )

    def check_connection(self) -> None:
        try:
            self.api_client.auth_log_in()
        finally:
            self.api_client.auth_log_out()

    def _ensure_category(self) -> None:
        categories = self.api_client.torrents_categories()
        log.debug("Found following categories in qBittorrent: %s", categories)
        if self.config.category_name in categories:
            category = categories.get(self.config.category_name)
            if category.get("savePath") == self.config.category_save_path:
                log.debug(
                    "Category '%s' already exists in qBittorrent with the correct save path.",
                    self.config.category_name,
                )
                return
            log.debug(
                "Category '%s' already exists in qBittorrent but with a different save path. Attempting to update it.",
                self.config.category_name,
            )
            try:
                self.api_client.torrents_edit_category(
                    name=self.config.category_name,
                    save_path=self.config.category_save_path,
                )
            except Conflict409Error:
                log.exception(
                    "Attempt to update category '%s' in qBittorrent with a different save path failed. The configured save path and the save path saved in Qbittorrent differ, manually update it in the qBittorrent WebUI or change the save path in the MiraMedia config to match the one in qBittorrent.",
                    self.config.category_name,
                )
        else:
            log.debug(
                "Category '%s' does not exist in qBittorrent. Attempting to create it.",
                self.config.category_name,
            )
            try:
                self.api_client.torrents_create_category(
                    name=self.config.category_name,
                    save_path=self.config.category_save_path,
                )
            except Conflict409Error:
                log.exception(
                    "Attempt to create category '%s' in qBittorrent failed. The category already exists but was not found in the initial category list, manually check if the category exists in the qBittorrent WebUI or change the category name in the MiraMedia config.",
                    self.config.category_name,
                )

    def find_job(self, torrent: Torrent) -> Torrent | None:
        try:
            self.api_client.auth_log_in()
            rows = self.api_client.torrents_info(torrent_hashes=torrent.hash)
        finally:
            self.api_client.auth_log_out()
        for row in rows:
            if str(row.get("hash", "")).lower() == torrent.hash:
                paused = str(row.get("state", "")).startswith(("paused", "stopped"))
                return torrent.model_copy(
                    update={
                        "status": TorrentStatus.paused
                        if paused
                        else TorrentStatus.downloading,
                    }
                )
        return None

    def download_torrent(
        self, indexer_result: IndexerQueryResult
    ) -> TorrentClientAddResult:
        """
        Add a torrent to the download client and return the torrent object.

        :param indexer_result: The indexer query result of the torrent file to download.
        :return: The torrent object with calculated hash and initial status.
        """
        save_path = torrent_title_path_component(indexer_result.title)
        answer = None
        created_in_client = True

        try:
            with before_client_add():
                source = load_torrent(indexer_result)
                torrent_hash = source.info_hash
                self.api_client.auth_log_in()
                self._ensure_category()
                existing = self.api_client.torrents_info(torrent_hashes=torrent_hash)
            if existing:
                created_in_client = False
                log.info(
                    "Torrent already in qBittorrent, reusing: %s",
                    indexer_result.title,
                )
            else:
                answer = self.api_client.torrents_add(
                    category=self.config.category_name,
                    urls=source.magnet,
                    torrent_files=source.content,
                    save_path=save_path,
                )
        finally:
            try:
                self.api_client.auth_log_out()
            except Exception as exc:  # noqa: BLE001 — preserve the original add outcome
                log.warning("qBittorrent logout failed (%s)", type(exc).__name__)

        # Newer servers answer with counters instead of a text.
        added = answer == "Ok." or (
            isinstance(answer, Mapping) and not answer.get("failure_count")
        )
        if created_in_client and not added:
            from miramedia.torrents.recovery import ClientRejectedError

            msg = "Failed to download torrent in qBittorrent."
            if answer == "Fails." or (
                isinstance(answer, Mapping)
                and answer.get("failure_count")
                and not answer.get("success_count")
                and not answer.get("pending_count")
            ):
                raise ClientRejectedError(msg)
            raise RuntimeError(msg)

        log.info("Successfully processed torrent: %s", indexer_result.title)

        # Create and return torrent object
        torrent = Torrent(
            status=TorrentStatus.unknown,
            title=indexer_result.title,
            quality=indexer_result.quality,
            hash=torrent_hash,
        )

        # Get initial status from download client
        (
            torrent.status,
            torrent.progress,
            torrent.num_peers,
            torrent.num_seeds,
            torrent.download_speed,
        ) = self.get_torrent_status(torrent)

        return TorrentClientAddResult(
            torrent=torrent, created_in_client=created_in_client
        )

    def remove_torrent(self, torrent: Torrent, delete_data: bool = False) -> None:
        """
        Remove a torrent from the download client.

        :param torrent: The torrent to remove.
        :param delete_data: Whether to delete the downloaded data.
        """
        log.info("Removing torrent: %s", torrent.title)
        try:
            self.api_client.auth_log_in()
            self.api_client.torrents_delete(
                torrent_hashes=torrent.hash, delete_files=delete_data
            )
        finally:
            self.api_client.auth_log_out()

    def get_torrent_status(
        self, torrent: Torrent
    ) -> tuple[TorrentStatus, float, int, int, int]:
        """
        Get the status and progress of a specific torrent.

        :param torrent: The torrent to get the status of.
        :return: A tuple of (status, progress, num_peers, num_seeds, download_speed_bytes).
        """
        try:
            self.api_client.auth_log_in()
            info = self.api_client.torrents_info(torrent_hashes=torrent.hash)
        finally:
            self.api_client.auth_log_out()

        if not info:
            log.warning("No information found for torrent: %s", torrent.id)
            return TorrentStatus.unknown, 0.0, 0, 0, 0

        torrent_info = info[0]
        state: str = torrent_info["state"]
        progress = round(torrent_info.get("progress", 0.0) * 100, 1)
        num_peers = int(torrent_info.get("num_leechs", 0) or 0)
        num_seeds = int(torrent_info.get("num_seeds", 0) or 0)
        dl_speed = int(torrent_info.get("dlspeed", 0) or 0)

        if state in self.DOWNLOADING_STATE:
            return TorrentStatus.downloading, progress, num_peers, num_seeds, dl_speed
        if state in self.FINISHED_STATE:
            return TorrentStatus.finished, 100.0, num_peers, num_seeds, 0
        if state in self.ERROR_STATE:
            return TorrentStatus.error, progress, num_peers, num_seeds, 0
        if state in self.UNKNOWN_STATE:
            return TorrentStatus.unknown, 0.0, 0, 0, 0
        return TorrentStatus.error, progress, num_peers, num_seeds, 0

    def pause_torrent(self, torrent: Torrent) -> None:
        """
        Pause a torrent download.

        :param torrent: The torrent to pause.
        """
        try:
            self.api_client.auth_log_in()
            self.api_client.torrents_pause(torrent_hashes=torrent.hash)
        finally:
            self.api_client.auth_log_out()

    def resume_torrent(self, torrent: Torrent) -> None:
        """
        Resume a torrent download.

        :param torrent: The torrent to resume.
        """
        try:
            self.api_client.auth_log_in()
            self.api_client.torrents_resume(torrent_hashes=torrent.hash)
        finally:
            self.api_client.auth_log_out()

    def get_torrent_files(self, torrent: Torrent) -> "list[TorrentFile] | None":
        """Fetch the file list from qBittorrent.

        Pre-metadata torrents return an empty list from ``torrents_files`` —
        treat that as "not yet known" so the post-add verifier keeps polling.
        """
        from miramedia.torrents.inspection import TorrentFile

        try:
            self.api_client.auth_log_in()
            files = self.api_client.torrents_files(torrent_hash=torrent.hash)
        except Exception:
            log.debug(
                "qBittorrent torrents_files lookup failed for %s",
                torrent.hash,
                exc_info=True,
            )
            return None
        finally:
            try:
                self.api_client.auth_log_out()
            except Exception:  # noqa: BLE001, S110
                pass
        if not files:
            return None
        out: list[TorrentFile] = []
        for f in files:
            name = f.get("name")
            if not name:
                continue
            try:
                size = int(f.get("size", 0) or 0)
            except (TypeError, ValueError):
                size = 0
            out.append(TorrentFile(path=Path(name), size=size))
        return out or None

    def skip_files(self, torrent: Torrent, paths: set[Path]) -> None:
        self.api_client.auth_log_in()
        try:
            files = self.api_client.torrents_files(torrent_hash=torrent.hash)
            # The API gives the ID of a file as ``index`` only since version 2.8.2.
            ids = [
                f.get("index", position)
                for position, f in enumerate(files)
                if Path(f.get("name") or "") in paths
            ]
            if ids:
                self.api_client.torrents_file_priority(
                    torrent_hash=torrent.hash, file_ids=ids, priority=0
                )
        finally:
            try:
                self.api_client.auth_log_out()
            except Exception:  # noqa: BLE001, S110
                pass
