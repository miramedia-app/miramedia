"""Seed fixed corpus and scaled datasets for storage search integration tests."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.config import MiraMediaConfig
from miramedia.file_status import ImportOutcome
from miramedia.movies.models import Movie, MovieFile
from miramedia.shows.models import Episode, EpisodeFile, Season, Show
from miramedia.torrents.models import Torrent
from miramedia.torrents.schemas import Quality, TorrentStatus

_REPO = Path(__file__).resolve().parents[2]
_CORPUS = json.loads(
    (_REPO / "tests/fixtures/storage_search_cases.json").read_text(encoding="utf-8")
)

SYNTHETIC_TORRENT_ID = uuid.UUID("00000000-0000-4000-8000-00000000beef")
_TIE_FILE_ID = uuid.UUID("00000000-0000-4000-8000-000000000099")
_STATES: list[str] = ["corrupt", "orphaned", "pending", "unknown", "healthy"]
_LABEL_SEASON = 1
_LABEL_EPISODE = 2


def _corpus_title_uuid(title_id: str) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"691-title:{title_id}")


def _corpus_season_uuid(title_id: str, number: int) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"691-season:{title_id}:{number}")


def _corpus_episode_uuid(title_id: str, season: int, episode: int) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"691-episode:{title_id}:{season}:{episode}")


def _gen_title_uuid(title_num: int, *, kind: Literal["show", "movie"]) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"691-gen-{kind}:{title_num:04d}")


def _gen_season_uuid(title_num: int, season: int) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_DNS, f"691-gen-show:{title_num:04d}:s{season}")


def _gen_episode_uuid(title_num: int, season: int, episode: int) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_DNS, f"691-gen-show:{title_num:04d}:s{season}:e{episode}"
    )


def expected_g5_match_totals(size: int) -> dict[str, int]:
    """Expected SQL match totals for G5 needles on ``seed_generated(size)`` data."""
    if size == 0:
        return {"broad": 0, "label": 0, "none": 0}
    broad = size
    none = size
    label = 0
    title_num = 1
    files_on_title = 0
    max_on_title = 1
    for i in range(size):
        if files_on_title >= max_on_title:
            title_num += 1
            files_on_title = 0
            max_on_title = ((title_num - 1) % 5) + 1
        files_on_title += 1
        if (i % 10) >= 6:
            continue
        season_n = _LABEL_SEASON if files_on_title == 1 else (i % 121)
        ep_n = _LABEL_EPISODE if files_on_title == 1 else ((i * 7) % 151)
        if season_n == _LABEL_SEASON and ep_n == _LABEL_EPISODE:
            label += 1
    return {"broad": broad, "label": label, "none": none}


async def _ensure_torrent(db: AsyncSession) -> None:
    existing = await db.get(Torrent, SYNTHETIC_TORRENT_ID)
    if existing is not None:
        return
    db.add(
        Torrent(
            id=SYNTHETIC_TORRENT_ID,
            status=TorrentStatus.finished,
            title="691 synthetic",
            quality=Quality.hd,
            hash="a" * 40,
            usenet=False,
        )
    )


def _torrent_id(raw: Any) -> uuid.UUID | None:
    if raw in (None, "null"):
        return None
    return SYNTHETIC_TORRENT_ID


async def seed_corpus(db: AsyncSession) -> None:
    """Insert titles and files from ``tests/fixtures/storage_search_cases.json``."""
    await _ensure_torrent(db)
    for title in _CORPUS["titles"]:
        tid = _corpus_title_uuid(title["title_id"])
        if title["media_type"] == "show":
            db.add(
                Show(
                    id=tid,
                    external_id=title["title_id"],
                    metadata_provider="native",
                    name=title["name"],
                    overview="",
                    year=2026,
                )
            )
        else:
            db.add(
                Movie(
                    id=tid,
                    external_id=title["title_id"],
                    metadata_provider="native",
                    name=title["name"],
                    overview="",
                    year=2026,
                )
            )
    await db.flush()
    seasons: set[tuple[str, int]] = set()
    episodes: set[tuple[str, int, int]] = set()
    for row in _CORPUS["files"]:
        if row["media_type"] != "show":
            continue
        title_id = row["title_id"]
        sn, en = row["season_number"], row["episode_number"]
        seasons.add((title_id, sn))
        episodes.add((title_id, sn, en))
    for title_id, sn in sorted(seasons):
        show_id = _corpus_title_uuid(title_id)
        db.add(Season(id=_corpus_season_uuid(title_id, sn), show_id=show_id, number=sn))
    for title_id, sn, en in sorted(episodes):
        db.add(
            Episode(
                id=_corpus_episode_uuid(title_id, sn, en),
                season_id=_corpus_season_uuid(title_id, sn),
                number=en,
                title="Ep",
                overview=None,
            )
        )
    await db.flush()
    for row in _CORPUS["files"]:
        cols = row["sql_columns"]
        import_status = ImportOutcome(cols["import_status"])
        file_id = uuid.UUID(row["file_id"])
        if row["media_type"] == "show":
            db.add(
                EpisodeFile(
                    id=file_id,
                    episode_id=_corpus_episode_uuid(
                        row["title_id"], row["season_number"], row["episode_number"]
                    ),
                    torrent_id=_torrent_id(cols.get("torrent_id")),
                    quality=Quality.hd,
                    variant=row.get("variant") or "",
                    extra="",
                    import_status=import_status,
                    import_error=cols.get("import_error"),
                    sha1=cols.get("sha1"),
                )
            )
        else:
            db.add(
                MovieFile(
                    id=file_id,
                    movie_id=_corpus_title_uuid(row["title_id"]),
                    torrent_id=_torrent_id(cols.get("torrent_id")),
                    quality=Quality.hd,
                    variant=row.get("variant") or "",
                    extra=str(file_id.int % 10_000),
                    import_status=import_status,
                    import_error=cols.get("import_error"),
                    sha1=cols.get("sha1"),
                )
            )
    await db.commit()


async def seed_generated(db: AsyncSession, size: int) -> None:
    """Insert ``size`` files across many titles (1-5 files each), 60% show / 40% movie."""
    await _ensure_torrent(db)
    if size == 0:
        await db.commit()
        return

    shows: dict[int, uuid.UUID] = {}
    movies: dict[int, uuid.UUID] = {}
    seasons_created: set[tuple[int, int]] = set()
    episodes_created: set[tuple[int, int, int]] = set()

    title_num = 1
    files_on_title = 0
    max_on_title = 1

    for i in range(size):
        if files_on_title >= max_on_title:
            title_num += 1
            files_on_title = 0
            max_on_title = ((title_num - 1) % 5) + 1
        files_on_title += 1

        is_movie = (i % 10) >= 6
        import_status, import_error, sha1, torrent_id = _state_columns(
            _STATES[i % len(_STATES)]
        )
        fid = (
            _TIE_FILE_ID
            if i == 0
            else uuid.uuid5(uuid.NAMESPACE_DNS, f"691-gen-file:{i}")
        )

        if is_movie:
            if title_num not in movies:
                mid = _gen_title_uuid(title_num, kind="movie")
                movies[title_num] = mid
                db.add(
                    Movie(
                        id=mid,
                        external_id=f"gen-movie-{title_num:04d}",
                        metadata_provider="native",
                        name=f"Title-{title_num:04d}",
                        overview="",
                        year=2026,
                    )
                )
            db.add(
                MovieFile(
                    id=fid,
                    movie_id=movies[title_num],
                    torrent_id=torrent_id,
                    quality=Quality.hd,
                    variant="",
                    extra=str(i),
                    import_status=import_status,
                    import_error=import_error,
                    sha1=sha1,
                )
            )
            continue

        if title_num not in shows:
            sid = _gen_title_uuid(title_num, kind="show")
            shows[title_num] = sid
            db.add(
                Show(
                    id=sid,
                    external_id=f"gen-show-{title_num:04d}",
                    metadata_provider="native",
                    name=f"Title-{title_num:04d}",
                    overview="",
                    year=2026,
                )
            )

        season_n = _LABEL_SEASON if files_on_title == 1 else (i % 121)
        ep_n = _LABEL_EPISODE if files_on_title == 1 else ((i * 7) % 151)
        if (title_num, season_n) not in seasons_created:
            seasons_created.add((title_num, season_n))
            db.add(
                Season(
                    id=_gen_season_uuid(title_num, season_n),
                    show_id=shows[title_num],
                    number=season_n,
                )
            )
        ep_key = (title_num, season_n, ep_n)
        if ep_key not in episodes_created:
            episodes_created.add(ep_key)
            db.add(
                Episode(
                    id=_gen_episode_uuid(title_num, season_n, ep_n),
                    season_id=_gen_season_uuid(title_num, season_n),
                    number=ep_n,
                    title="Ep",
                    overview=None,
                )
            )
        db.add(
            EpisodeFile(
                id=fid,
                episode_id=_gen_episode_uuid(title_num, season_n, ep_n),
                torrent_id=torrent_id,
                quality=Quality.hd,
                variant="",
                extra=str(i),
                import_status=import_status,
                import_error=import_error,
                sha1=sha1,
            )
        )

    await db.commit()


def _state_columns(
    state: str,
) -> tuple[ImportOutcome, str | None, str | None, uuid.UUID | None]:
    if state == "corrupt":
        return (
            ImportOutcome.imported,
            "sha1 mismatch: synthetic",
            "a" * 40,
            SYNTHETIC_TORRENT_ID,
        )
    if state == "unknown":
        return ImportOutcome.imported, None, None, SYNTHETIC_TORRENT_ID
    if state == "healthy":
        return ImportOutcome.imported, None, "b" * 40, SYNTHETIC_TORRENT_ID
    if state == "orphaned":
        return ImportOutcome.failed_io, "synthetic", None, None
    return ImportOutcome.failed_no_match, None, None, SYNTHETIC_TORRENT_ID


def isolated_storage_config(tmp_path: Path) -> MiraMediaConfig:
    """Config with only tmp_path library roots (no singleton mutation)."""
    shows = tmp_path / "shows"
    movies = tmp_path / "movies"
    shows.mkdir(exist_ok=True)
    movies.mkdir(exist_ok=True)
    cfg = MiraMediaConfig.load_isolated()
    cfg.misc.show_directory = shows
    cfg.misc.movie_directory = movies
    cfg.misc.show_libraries = []
    cfg.misc.movie_libraries = []
    return cfg


def expected_generated_walk_keys(size: int, *, q: str = "title") -> list[str]:
    """Ordered storage keys for ``seed_generated(size)`` without hitting the repository."""
    from miramedia.storage.states import STATE_RANK, classify_sql_state

    if size == 0:
        return []
    if q != "title":
        msg = f"unsupported walk needle {q!r}"
        raise ValueError(msg)
    entries: list[tuple[int, uuid.UUID, int, Literal["show", "movie"]]] = []
    title_num = 1
    files_on_title = 0
    max_on_title = 1
    for i in range(size):
        if files_on_title >= max_on_title:
            title_num += 1
            files_on_title = 0
            max_on_title = ((title_num - 1) % 5) + 1
        files_on_title += 1
        is_movie = (i % 10) >= 6
        import_status, import_error, sha1, torrent_id = _state_columns(
            _STATES[i % len(_STATES)]
        )
        fid = (
            _TIE_FILE_ID
            if i == 0
            else uuid.uuid5(uuid.NAMESPACE_DNS, f"691-gen-file:{i}")
        )
        sql_state = classify_sql_state(
            import_status=import_status,
            import_error=import_error,
            sha1=sha1,
            torrent_id=torrent_id,
        )
        rank = STATE_RANK[sql_state]
        media: Literal["show", "movie"] = "movie" if is_movie else "show"
        type_sort = 1 if is_movie else 0
        entries.append((rank, fid, type_sort, media))
    entries.sort(key=lambda row: (row[0], row[1], row[2]))
    return [format_key(media, fid) for _rank, fid, _type_sort, media in entries]


def format_key(media_type: Literal["show", "movie"], file_id: uuid.UUID) -> str:
    return f"{media_type}:{file_id}"
