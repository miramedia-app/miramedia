"""In-process attempt store for the client ownership tests."""

from typing import Any
from uuid import UUID

from miramedia.torrents.recovery import AcquisitionOutcomeUnknownError
from miramedia.torrents.recovery_models import AcquisitionAttempt


class MemoryAttempts:
    def __init__(self) -> None:
        self.rows: dict[UUID, AcquisitionAttempt] = {}

    async def prepare(self, item: AcquisitionAttempt) -> None:
        if item.operation_key and any(
            row.operation_key == item.operation_key for row in self.rows.values()
        ):
            raise AcquisitionOutcomeUnknownError
        self.rows[item.id] = item

    async def get(self, attempt_id: UUID) -> AcquisitionAttempt:
        return self.rows[attempt_id]

    async def linked_job(self, item: AcquisitionAttempt) -> UUID | None:
        for row in self.rows.values():
            if (
                row.action == "add"
                and row.state == "confirmed"
                and row.media_id == item.media_id
                and row.payload_key == item.payload_key
                and row.client_key == item.client_key
                and (
                    row.source_revision == item.source_revision
                    if item.job_id is None
                    else row.job_id == item.job_id
                )
                and row.scope == item.scope
            ):
                return row.torrent_id
        return None

    async def advance(
        self, item: AcquisitionAttempt, state: str, **changes: Any
    ) -> None:
        assert self.rows[item.id].revision == item.revision
        item.revision += 1
        item.state = state
        if state in ("confirmed", "rejected", "expired"):
            item.operation_key = None
        for name, value in changes.items():
            setattr(item, name, value)
