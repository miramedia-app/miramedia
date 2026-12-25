"""The filters, the sorts, and the matching total of the Downloads list."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.torrents.models import Torrent
from miramedia.torrents.repository import TorrentRepository
from miramedia.torrents.schemas import (
    MediaType,
    Quality,
    TorrentListQuery,
    TorrentSort,
    TorrentStatus,
)
from tests.integration.builders import insert_movie_file, insert_show_episode_file

pytestmark = pytest.mark.integration

_START = datetime(2026, 1, 1, tzinfo=UTC)


async def _seed(db: AsyncSession) -> None:
    """beta = show, Alpha_1 = movie, gamma = no title. gamma is the newest."""
    show, episode_file = await insert_show_episode_file(db)
    movie, movie_file = await insert_movie_file(db)
    show.name, movie.name = "Zebra Show", "Apple Movie"
    rows = [
        Torrent(
            id=uuid.uuid4(),
            title=title,
            status=status,
            quality=quality,
            hash=letter * 40,
            usenet=False,
            created_at=_START + timedelta(days=day),
        )
        for day, (title, status, quality, letter) in enumerate(
            [
                ("beta.S01", TorrentStatus.downloading, Quality.hd, "b"),
                ("Alpha_1", TorrentStatus.finished, Quality.fullhd, "a"),
                ("gamma", TorrentStatus.error, Quality.hd, "c"),
            ]
        )
    ]
    db.add_all(rows)
    await db.flush()
    episode_file.torrent_id, movie_file.torrent_id = rows[0].id, rows[1].id
    await db.commit()


@pytest.mark.parametrize(
    ("query", "titles"),
    [
        ({}, ["gamma", "Alpha_1", "beta.S01"]),
        ({"q": "zebra"}, ["beta.S01"]),
        ({"q": "APPLE"}, ["Alpha_1"]),
        ({"q": "_"}, ["Alpha_1"]),
        ({"q": "  "}, ["gamma", "Alpha_1", "beta.S01"]),
        (
            {"status": [TorrentStatus.error, TorrentStatus.finished]},
            ["gamma", "Alpha_1"],
        ),
        ({"quality": [Quality.hd], "media_type": MediaType.show}, ["beta.S01"]),
        ({"media_type": MediaType.movie}, ["Alpha_1"]),
        ({"sort": TorrentSort.title}, ["Alpha_1", "beta.S01", "gamma"]),
        ({"sort": TorrentSort.title_desc}, ["gamma", "beta.S01", "Alpha_1"]),
        ({"sort": TorrentSort.media}, ["Alpha_1", "beta.S01", "gamma"]),
        ({"sort": TorrentSort.media_desc}, ["beta.S01", "Alpha_1", "gamma"]),
    ],
)
def test_list_query(run_async, db, query: dict, titles: list[str]) -> None:
    async def run() -> None:
        await _seed(db)
        repository = TorrentRepository(db)
        parsed = TorrentListQuery(**query)
        rows, total, _ = await repository.get_torrents_paginated(query=parsed)
        assert [row.title for row in rows] == titles
        assert total == len(titles)
        page, total, _ = await repository.get_torrents_paginated(
            query=parsed, limit=1, offset=len(titles) - 1
        )
        assert [row.title for row in page] == titles[-1:]
        assert total == len(titles)

    run_async(run())
