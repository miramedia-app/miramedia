"""Set-oriented SQL for storage-health counts and bounded file pages."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    Text,
    and_,
    bindparam,
    case,
    cast,
    func,
    literal,
    or_,
    select,
    text,
    true,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import SQLColumnExpression
from sqlalchemy.sql.selectable import Select as SelectType

from miramedia.movies.models import Movie, MovieFile
from miramedia.movies.schemas import MovieFile as MovieFileSchema
from miramedia.search_text import ecma_trim
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.shows.schemas import EpisodeFile as EpisodeFileSchema
from miramedia.storage.states import (
    STATE_RANK,
    SqlHealthState,
    corrupt_clause,
    healthy_clause,
    imported_clause,
    missing_clause,
    orphaned_clause,
    pending_clause,
    unknown_clause,
)
from miramedia.torrents.integrity import Sha1MismatchPageKey

type ClauseFn = Callable[[type[EpisodeFile | MovieFile]], ColumnElement[bool]]

_ICU_COLLATION = "und-x-icu"
MISSING_CHECK_TASK = "miramedia.scheduler:check_missing_files_task"


def normalize_storage_query(q: str | None) -> str | None:
    """Trimmed needle text for SQL, or ``None`` when there is no filter."""
    return ecma_trim(q)


def _pad_number_expr(column: SQLColumnExpression[int]) -> SQLColumnExpression[str]:
    return case(
        (column.between(0, 9), literal("0") + cast(column, Text)),
        else_=cast(column, Text),
    )


def _episode_label_expr(
    season_number: SQLColumnExpression[int],
    episode_number: SQLColumnExpression[int],
) -> SQLColumnExpression[str]:
    return (
        literal("s")
        + _pad_number_expr(season_number)
        + literal("e")
        + _pad_number_expr(episode_number)
    )


def _needle_lower(q_trimmed: str) -> SQLColumnExpression[str]:
    bp = bindparam("storage_q", q_trimmed, type_=Text)
    return func.lower(cast(bp, Text).collate(_ICU_COLLATION))


def _title_contains(
    needle: SQLColumnExpression[str], name: SQLColumnExpression[str]
) -> SQLColumnExpression[bool]:
    return func.strpos(func.lower(name.collate(_ICU_COLLATION)), needle) > 0


class StorageHealthPage:
    __slots__ = ("keys", "total")

    def __init__(self, keys: list[Sha1MismatchPageKey], total: int) -> None:
        self.keys = keys
        self.total = total


_CLAUSE_BY_STATE: dict[SqlHealthState, ClauseFn] = {
    "missing": missing_clause,
    "corrupt": corrupt_clause,
    "unknown": unknown_clause,
    "orphaned": orphaned_clause,
    "pending": pending_clause,
    "healthy": healthy_clause,
}


def _state_rank_expr(table: type[EpisodeFile | MovieFile]) -> ColumnElement[int]:
    return case(
        (missing_clause(table), STATE_RANK["missing"]),
        (corrupt_clause(table), STATE_RANK["corrupt"]),
        (orphaned_clause(table), STATE_RANK["orphaned"]),
        (pending_clause(table), STATE_RANK["pending"]),
        (unknown_clause(table), STATE_RANK["unknown"]),
        (healthy_clause(table), STATE_RANK["healthy"]),
        else_=STATE_RANK["healthy"],
    )


class StorageHealthRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def _count_stmt(self, table: type[EpisodeFile | MovieFile]) -> SelectType:
        return select(
            func.count().filter(imported_clause(table)).label("imported"),
            func.count().filter(missing_clause(table)).label("missing"),
            func.count().filter(healthy_clause(table)).label("healthy"),
            func.count().filter(unknown_clause(table)).label("unknown"),
            func.count().filter(corrupt_clause(table)).label("corrupt"),
            func.count().filter(orphaned_clause(table)).label("orphaned"),
            func.count().filter(pending_clause(table)).label("pending"),
        ).select_from(table)

    async def _count_table(
        self, table: type[EpisodeFile | MovieFile]
    ) -> dict[str, int]:
        row = (await self.db.execute(self._count_stmt(table))).one()
        return {
            "imported": int(row.imported or 0),
            "missing": int(row.missing or 0),
            "healthy": int(row.healthy or 0),
            "unknown": int(row.unknown or 0),
            "corrupt": int(row.corrupt or 0),
            "orphaned": int(row.orphaned or 0),
            "pending": int(row.pending or 0),
        }

    async def count_buckets(self) -> dict[str, int]:
        show_counts = await self._count_table(EpisodeFile)
        movie_counts = await self._count_table(MovieFile)
        return {key: show_counts[key] + movie_counts[key] for key in show_counts}

    def _keys_select(
        self,
        *,
        media_type: Literal["show", "movie"],
        state: SqlHealthState | None,
        q: str | None,
    ) -> Select:
        table: type[EpisodeFile | MovieFile]
        type_sort: int
        if media_type == "show":
            table = EpisodeFile
            type_sort = 0
        else:
            table = MovieFile
            type_sort = 1
        rank = _state_rank_expr(table) if state is None else literal(STATE_RANK[state])
        stmt = select(
            rank.label("state_rank"),
            literal(type_sort).label("type_sort"),
            table.id.label("file_id"),
        )
        predicates: list[ColumnElement[bool]] = []
        if state is not None:
            predicates.append(_CLAUSE_BY_STATE[state](table))
        if q:
            needle = _needle_lower(q)
            if media_type == "show":
                title_hits = select(Show.id).where(_title_contains(needle, Show.name))
                stmt = (
                    stmt.select_from(EpisodeFile)
                    .join(Episode, EpisodeFile.episode_id == Episode.id)
                    .join(Season, Episode.season_id == Season.id)
                )
                predicates.append(
                    or_(
                        Season.show_id.in_(title_hits),
                        func.strpos(
                            _episode_label_expr(Season.number, Episode.number),
                            needle,
                        )
                        > 0,
                    )
                )
            else:
                title_hits = select(Movie.id).where(_title_contains(needle, Movie.name))
                stmt = stmt.select_from(MovieFile)
                predicates.append(MovieFile.movie_id.in_(title_hits))
        if predicates:
            stmt = stmt.where(and_(*predicates))
        return stmt

    async def paginate_keys(
        self,
        *,
        offset: int,
        limit: int,
        state: SqlHealthState | None = None,
        media_type: Literal["show", "movie"] | None = None,
        q: str | None = None,
    ) -> StorageHealthPage:
        query = normalize_storage_query(q)
        parts: list[Select] = []
        if media_type in (None, "show"):
            parts.append(self._keys_select(media_type="show", state=state, q=query))
        if media_type in (None, "movie"):
            parts.append(self._keys_select(media_type="movie", state=state, q=query))
        union = union_all(*parts).subquery("health_keys")
        total_cte = (
            select(func.count().label("total")).select_from(union).cte("health_total")
        )
        page_cte = (
            select(union.c.state_rank, union.c.type_sort, union.c.file_id)
            .order_by(union.c.state_rank, union.c.file_id, union.c.type_sort)
            .offset(offset)
            .limit(limit)
            .cte("health_page")
        )
        stmt = (
            select(
                total_cte.c.total,
                page_cte.c.state_rank,
                page_cte.c.type_sort,
                page_cte.c.file_id,
            )
            .select_from(total_cte.outerjoin(page_cte, true()))
            .order_by(
                page_cte.c.state_rank.asc().nulls_last(),
                page_cte.c.file_id.asc().nulls_last(),
                page_cte.c.type_sort.asc().nulls_last(),
            )
        )
        rows = (await self.db.execute(stmt)).all()
        if not rows:
            return StorageHealthPage(keys=[], total=0)
        total = int(rows[0][0])
        keys = [
            Sha1MismatchPageKey(
                media_type="show" if type_sort == 0 else "movie",
                file_id=file_id,
            )
            for _total, _rank, type_sort, file_id in rows
            if file_id is not None
        ]
        return StorageHealthPage(keys=keys, total=total)

    async def get_episode_files_by_ids(
        self, file_ids: list[UUID]
    ) -> dict[UUID, EpisodeFileSchema]:
        if not file_ids:
            return {}
        stmt = select(EpisodeFile).where(EpisodeFile.id.in_(file_ids))
        rows = (await self.db.execute(stmt)).scalars().all()
        return {row.id: EpisodeFileSchema.model_validate(row) for row in rows}

    async def get_movie_files_by_ids(
        self, file_ids: list[UUID]
    ) -> dict[UUID, MovieFileSchema]:
        if not file_ids:
            return {}
        stmt = select(MovieFile).where(MovieFile.id.in_(file_ids))
        rows = (await self.db.execute(stmt)).scalars().all()
        return {row.id: MovieFileSchema.model_validate(row) for row in rows}

    async def missing_checked_at(self) -> datetime | None:
        """The end of the last finished check for missing files."""
        # The job tables do not exist before the first start of the server.
        if await self.db.scalar(text("SELECT to_regclass('dbos.workflow_status')")):
            finished_ms = await self.db.scalar(
                text(
                    "SELECT max(updated_at) FROM dbos.workflow_status "
                    "WHERE name = :name AND status = 'SUCCESS'"
                ),
                {"name": MISSING_CHECK_TASK},
            )
            if finished_ms is not None:
                return datetime.fromtimestamp(finished_ms / 1000, UTC)
        return None

    async def list_title_library_pairs(
        self,
    ) -> list[tuple[Literal["show", "movie"], str]]:
        show_q = select(literal("show"), Show.library)
        movie_q = select(literal("movie"), Movie.library)
        stmt = union_all(show_q, movie_q)
        rows = (await self.db.execute(stmt)).all()
        pairs: set[tuple[Literal["show", "movie"], str]] = set()
        for raw_kind, raw in rows:
            kind: Literal["show", "movie"] = "show" if raw_kind == "show" else "movie"
            name = (raw or "").strip()
            if name and name != "Default":
                pairs.add((kind, name))
        return sorted(pairs)
