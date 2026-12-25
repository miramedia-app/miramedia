from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.database import release_session_before_external_io
from miramedia.logs.models import ActivityLog

_EXPORT_PAGE_SIZE = 1000


class LogRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_paginated(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        level: str | None = None,
        module: str | None = None,
        search: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[list[ActivityLog], int]:
        stmt = select(ActivityLog)
        count_stmt = select(func.count()).select_from(ActivityLog)

        if level:
            stmt = stmt.where(ActivityLog.level == level.upper())
            count_stmt = count_stmt.where(ActivityLog.level == level.upper())
        if module:
            stmt = stmt.where(ActivityLog.module.icontains(module, autoescape=True))
            count_stmt = count_stmt.where(
                ActivityLog.module.icontains(module, autoescape=True)
            )
        if search:
            stmt = stmt.where(ActivityLog.message.icontains(search, autoescape=True))
            count_stmt = count_stmt.where(
                ActivityLog.message.icontains(search, autoescape=True)
            )
        if start:
            stmt = stmt.where(ActivityLog.timestamp >= start)
            count_stmt = count_stmt.where(ActivityLog.timestamp >= start)
        if end:
            stmt = stmt.where(ActivityLog.timestamp <= end)
            count_stmt = count_stmt.where(ActivityLog.timestamp <= end)

        total = await self.db.scalar(count_stmt) or 0
        result = await self.db.scalars(
            stmt.order_by(ActivityLog.timestamp.desc()).offset(offset).limit(limit)
        )
        return list(result.all()), total

    async def delete_older_than(self, cutoff: datetime) -> int:
        stmt = delete(ActivityLog).where(ActivityLog.timestamp < cutoff)
        result = await self.db.execute(stmt)
        await self.db.commit()
        return result.rowcount

    async def delete_all(self) -> int:
        stmt = delete(ActivityLog)
        result = await self.db.execute(stmt)
        await self.db.commit()
        return result.rowcount

    async def iter_filtered(
        self,
        *,
        level: str | None = None,
        module: str | None = None,
        search: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        max_rows: int = 100_000,
    ) -> AsyncIterator[ActivityLog]:
        """Stream filtered logs newest-first for export. Capped at ``max_rows`` to avoid
        accidental multi-GB downloads."""
        stmt = select(ActivityLog)
        if level:
            stmt = stmt.where(ActivityLog.level == level.upper())
        if module:
            stmt = stmt.where(ActivityLog.module.icontains(module, autoescape=True))
        if search:
            stmt = stmt.where(ActivityLog.message.icontains(search, autoescape=True))
        if start:
            stmt = stmt.where(ActivityLog.timestamp >= start)
        if end:
            stmt = stmt.where(ActivityLog.timestamp <= end)
        stmt = stmt.order_by(ActivityLog.timestamp.desc(), ActivityLog.id.desc())
        position = tuple_(ActivityLog.timestamp, ActivityLog.id)
        page = stmt
        while max_rows > 0:
            size = min(max_rows, _EXPORT_PAGE_SIZE)
            rows = (await self.db.scalars(page.limit(size))).all()
            # A slow client must not hold a connection while it reads.
            await release_session_before_external_io(self.db)
            for row in rows:
                yield row
            if len(rows) < size:
                return
            max_rows -= size
            page = stmt.where(position < (rows[-1].timestamp, rows[-1].id))
