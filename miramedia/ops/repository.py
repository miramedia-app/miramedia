"""Database reads of the operations routes."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def slowest_queries(db: AsyncSession) -> list[dict]:
    """The ten slowest statements. Fails without the pg_stat_statements extension."""
    rows = await db.execute(
        text(
            """
            SELECT query, calls, mean_exec_time::float AS mean_ms,
                   total_exec_time::float AS total_ms
            FROM pg_stat_statements
            ORDER BY mean_exec_time DESC
            LIMIT 10
            """
        )
    )
    return [dict(row._mapping) for row in rows]
