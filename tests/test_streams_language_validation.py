"""Regression: subtitle language path segments are validated before disk/DB access."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock

import pytest

from miramedia.movies.schemas import MovieId
from miramedia.shows.schemas import EpisodeId
from tests.test_stream_file_binding import stream_client

PREFIX = "/api/v1/streams"


def test_movie_subtitle_route_rejects_invalid_language_pattern(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie_id = MovieId(uuid.uuid4())
    file_id = uuid.uuid4()
    resolve = AsyncMock()
    monkeypatch.setattr("miramedia.streams.router._serve_subtitle", resolve)

    with stream_client() as client:
        response = client.get(
            f"{PREFIX}/subtitles/movies/{movie_id}/a%20b?file_id={file_id}"
        )

    assert response.status_code == 422
    resolve.assert_not_awaited()


def test_episode_subtitle_route_rejects_invalid_language_pattern(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    episode_id = EpisodeId(uuid.uuid4())
    file_id = uuid.uuid4()
    resolve = AsyncMock()
    monkeypatch.setattr("miramedia.streams.router._serve_subtitle", resolve)

    with stream_client() as client:
        response = client.get(
            f"{PREFIX}/subtitles/episodes/{episode_id}/a%20b?file_id={file_id}"
        )

    assert response.status_code == 422
    resolve.assert_not_awaited()
