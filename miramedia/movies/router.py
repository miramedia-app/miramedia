import asyncio
from typing import Annotated
from uuid import UUID

from cachetools import TTLCache
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_READ,
    SCOPE_LIBRARY_WRITE,
    token_scope,
)
from miramedia.auth.users import (
    CurrentUserDep,
    current_active_user,
    current_superuser,
    require_can_add_media,
)
from miramedia.config import MiraMediaConfig
from miramedia.core.schemas import (
    LibraryMoveResult,
    MediaAddQueued,
    MediaLibrary,
    ResponseModel,
)
from miramedia.database import release_session_before_external_io
from miramedia.exceptions import NotFoundError
from miramedia.library_access import is_limited, library_access
from miramedia.media_mutation_lock import mutate_media_files
from miramedia.metadata.dependencies import metadata_provider_dep
from miramedia.metadata.schemas import MetaDataProviderSearchResult
from miramedia.movies.dependencies import (
    movie_dep,
    movie_repository_dep,
    movie_service_dep,
)
from miramedia.movies.schemas import (
    Movie,
    MovieLookup,
    PublicMovie,
    PublicMovieFile,
)
from miramedia.playback.filters import movie_watched
from miramedia.recommended_discovery_cache import (
    _RECOMMENDED_MOVIES_CACHE,
    recommended_cache_key,
)
from miramedia.subtitles.dependencies import subtitle_service_dep
from miramedia.subtitles.schemas import SubtitleFile
from miramedia.torrents.schemas import RichTorrent

router = APIRouter(
    prefix="/movies",
    tags=["movies"],
    dependencies=[Depends(current_active_user)],
)
# Another process can change the library, so the values stay for a short time.
_FACETS_CACHE: TTLCache = TTLCache(maxsize=1, ttl=15)


class PreferredQualityBody(BaseModel):
    preferred_quality: list[str] | None = None


class QualityUpgradesBody(BaseModel):
    quality_upgrades: bool | None = None
    upgrade_until_quality: str | None = None


class PreferredCodecBody(BaseModel):
    preferred_codec: list[str] | None = None


class MediaFacetOptions(ResponseModel):
    libraries: list[str] = Field(default_factory=list)
    genres: list[str] = Field(default_factory=list)
    decades: list[int] = Field(default_factory=list)


class MovieDetailBundle(ResponseModel):
    movie: PublicMovie
    files: list[PublicMovieFile] = Field(default_factory=list)
    subtitles: list[SubtitleFile] = Field(default_factory=list)


def _validate_option_names(
    values: list[str] | None, enabled: set[str], kind: str
) -> None:
    if not values:
        return
    invalid = [v for v in values if v not in enabled]
    if invalid:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{kind.capitalize()} {invalid!r} not enabled. Enabled: {sorted(enabled)}",
        )


# -----------------------------------------------------------------------------
# METADATA & SEARCH
# -----------------------------------------------------------------------------


@router.get("/search")
@token_scope(SCOPE_LIBRARY_READ)
async def search_for_movie(
    query: Annotated[str, Query()],
    movie_service: movie_service_dep,
) -> list[MetaDataProviderSearchResult]:
    """Search for a movie across enabled providers in precedence order
    (TMDB → TVDB → Cinemeta), returning the first non-empty hit."""
    await release_session_before_external_io(movie_service.movie_repository.db)
    return await movie_service.discover_movies(query=query)


@router.get("/lookup/{imdb_id}")
@token_scope(SCOPE_LIBRARY_READ)
async def lookup_movie_by_imdb(
    imdb_id: str,
    metadata_provider: metadata_provider_dep,
    movie_service: movie_service_dep,
) -> MovieLookup:
    """Look up enriched metadata (overview, rating, year) for an IMDb id, pre-add."""
    enrich = getattr(metadata_provider, "enrich_movie_result", None)
    if enrich is not None:
        await release_session_before_external_io(movie_service.movie_repository.db)
        result = await asyncio.to_thread(enrich, imdb_id)
        if result:
            return MovieLookup.model_validate(result)
    return MovieLookup()


@router.get("/recommended")
@token_scope(SCOPE_LIBRARY_READ)
async def get_popular_movies(
    response: Response,
    movie_service: movie_service_dep,
    skip: Annotated[int, Query(ge=0, le=5000)] = 0,
) -> list[MetaDataProviderSearchResult]:
    """Recommended/popular movies across enabled providers in precedence order
    (TMDB → TVDB → Cinemeta). Provider search cached 1h server-side; the
    response is not browser-cached (no-store) because the added/id library
    flags are per-request state and would otherwise show a stale "Add"."""
    response.headers["Cache-Control"] = "private, no-store"
    await release_session_before_external_io(movie_service.movie_repository.db)
    return await _RECOMMENDED_MOVIES_CACHE.get(
        recommended_cache_key(skip),
        lambda: movie_service.discover_movies(skip=skip),
        movie_service.annotate_search_results,
    )


# -----------------------------------------------------------------------------
# MOVIES
# -----------------------------------------------------------------------------


@router.get("")
@token_scope(SCOPE_LIBRARY_READ)
async def get_all_movies(
    movie_service: movie_service_dep,
    response: Response,
    user: CurrentUserDep,
    limit: Annotated[int, Query(gt=0, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str | None, Query()] = None,
    sort: Annotated[str | None, Query()] = None,
    library: Annotated[list[str] | None, Query()] = None,
    exclude_library: Annotated[list[str] | None, Query()] = None,
    genre: Annotated[list[str] | None, Query()] = None,
    exclude_genre: Annotated[list[str] | None, Query()] = None,
    decade: Annotated[list[int] | None, Query()] = None,
    exclude_decade: Annotated[list[int] | None, Query()] = None,
    status_filter: Annotated[list[str] | None, Query(alias="status")] = None,
    exclude_status: Annotated[list[str] | None, Query()] = None,
    watched: Annotated[bool | None, Query()] = None,
) -> list[PublicMovie]:
    """List movies with bounded SQL pagination and computed download/status fields.

    Pagination is always pushed into SQL so only the requested page is
    eager-loaded. ``limit`` defaults to 100 (max 500); ``X-Total-Count``
    reports the filtered total. ``watched`` compares the state of the caller.
    """
    page, total = await movie_service.get_paginated_public_movies(
        offset=offset,
        limit=limit,
        query=q,
        sort=sort,
        libraries=library,
        excluded_libraries=exclude_library,
        genres=genre,
        excluded_genres=exclude_genre,
        decades=decade,
        excluded_decades=exclude_decade,
        statuses=status_filter,
        excluded_statuses=exclude_status,
        watched=None if watched is None else movie_watched(user.id, watched),
    )
    response.headers["X-Total-Count"] = str(total)
    return page


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_can_add_media)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def add_a_movie(
    movie_service: movie_service_dep,
    metadata_provider: metadata_provider_dep,
    movie_id: Annotated[str, Query()],
    language: Annotated[str | None, Query()] = None,
) -> Movie | MediaAddQueued:
    """Add a movie to the library.

    If the movie is already tracked, returns it synchronously. Otherwise
    enqueues a background task that fetches metadata + persists the movie;
    the endpoint returns immediately so the UI stays interactive.
    """
    try:
        existing = await movie_service.get_movie_by_external_id(
            external_id=movie_id, metadata_provider=metadata_provider.name
        )
    except NotFoundError:
        existing = None
    if existing:
        return existing

    from miramedia.scheduler import add_movie_task

    await add_movie_task.enqueue(
        external_id=movie_id,
        metadata_provider_name=metadata_provider.name,
        language=language,
    )
    return MediaAddQueued(external_id=movie_id)


@router.get("/libraries")
@token_scope(SCOPE_LIBRARY_READ)
def get_movie_libraries(user: CurrentUserDep) -> list[MediaLibrary]:
    """
    Get the names of the configured movie libraries. The settings API has the paths.
    """
    access = library_access(user)
    return [
        MediaLibrary(name=library.name)
        for library in MiraMediaConfig().misc.movie_libraries
        if access is None or access.movies is None or library.name in access.movies
    ]


@router.get("/facets")
@token_scope(SCOPE_LIBRARY_READ)
async def get_movie_facets(movie_repository: movie_repository_dep) -> MediaFacetOptions:
    # The cache has the options of all libraries.
    limited = is_limited(movie_repository.db)
    cached = None if limited else _FACETS_CACHE.get("all")
    if cached is None:
        cached = await movie_repository.get_movie_facets()
        if not limited:
            _FACETS_CACHE["all"] = cached
    return MediaFacetOptions(**cached)


@router.get("/{movie_id}/detail-bundle")
@token_scope(SCOPE_LIBRARY_READ)
async def get_movie_detail_bundle(
    movie: movie_dep,
    movie_service: movie_service_dep,
    subtitle_service: subtitle_service_dep,
) -> MovieDetailBundle:
    return MovieDetailBundle(
        movie=await movie_service.get_public_movie_by_id(movie=movie),
        files=await movie_service.get_public_movie_files(movie=movie),
        subtitles=await subtitle_service.get_movie_subtitle_files(movie.id),
    )


# -----------------------------------------------------------------------------
# MOVIES - SINGLE RESOURCE
# -----------------------------------------------------------------------------


@router.get("/{movie_id}")
@token_scope(SCOPE_LIBRARY_READ)
async def get_movie_by_id(
    movie_service: movie_service_dep, movie: movie_dep
) -> PublicMovie:
    """
    Get details for a specific movie.
    """
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.delete(
    "/{movie_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_a_movie(
    movie_service: movie_service_dep,
    movie: movie_dep,
    delete_files_on_disk: Annotated[bool, Query()] = False,
) -> None:
    """
    Delete a movie from the library.
    """

    async def delete() -> None:
        await movie_service.delete_movie(
            movie=await movie_service.get_movie_by_id(movie.id),
            delete_files_on_disk=delete_files_on_disk,
        )

    await mutate_media_files(
        movie_service.movie_repository.db, "movie", [movie.id], delete
    )


@router.post(
    "/{movie_id}/library",
    dependencies=[Depends(current_superuser)],
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_library(
    movie: movie_dep,
    movie_service: movie_service_dep,
    library: Annotated[str, Query()],
) -> None:
    """
    Set the library path for a Movie.
    """
    await mutate_media_files(
        movie_service.movie_repository.db,
        "movie",
        [movie.id],
        lambda: movie_service.set_movie_library(movie=movie, library=library),
    )


@router.post(
    "/{movie_id}/move-library",
    dependencies=[Depends(current_superuser)],
    status_code=status.HTTP_200_OK,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def move_movie_library(
    movie: movie_dep,
    movie_service: movie_service_dep,
    target_library: Annotated[str, Query()],
    delete_source: Annotated[bool, Query()] = True,
) -> LibraryMoveResult:
    """Phase 8.1 — physically move a movie's directory under a new library."""

    async def move() -> LibraryMoveResult:
        return await movie_service.move_movie_library(
            movie=await movie_service.get_movie_by_id(movie.id),
            target_library=target_library,
            delete_source=delete_source,
        )

    try:
        return await mutate_media_files(
            movie_service.movie_repository.db, "movie", [movie.id], move
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.post(
    "/{movie_id}/preferred-quality",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_preferred_quality(
    movie: movie_dep,
    movie_service: movie_service_dep,
    body: PreferredQualityBody,
) -> PublicMovie:
    """Set the preferred qualities for a movie.

    ``preferred_quality`` semantics:
      - ``None``: inherit the global default.
      - ``[]``: explicit "Any" — keep all enabled-quality results without
        adding any quality score.
      - non-empty list of enabled option names: whitelist those options.
    """
    _validate_option_names(
        body.preferred_quality,
        {opt.name for opt in MiraMediaConfig().indexers.quality_options if opt.enabled},
        "quality",
    )
    movie = await movie_service.set_movie_preferred_quality(
        movie=movie, preferred_quality=body.preferred_quality
    )
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.post(
    "/{movie_id}/quality-upgrades",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_quality_upgrades(
    movie: movie_dep,
    movie_service: movie_service_dep,
    body: QualityUpgradesBody,
) -> PublicMovie:
    """Set the quality upgrade rule of a movie. ``None`` uses the global setting."""
    _validate_option_names(
        [body.upgrade_until_quality] if body.upgrade_until_quality else None,
        {opt.name for opt in MiraMediaConfig().indexers.quality_options if opt.enabled},
        "quality",
    )
    movie = await movie_service.set_quality_upgrades(
        movie,
        quality_upgrades=body.quality_upgrades,
        upgrade_until_quality=body.upgrade_until_quality or None,
    )
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.post(
    "/{movie_id}/preferred-codec",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_preferred_codec(
    movie: movie_dep,
    movie_service: movie_service_dep,
    body: PreferredCodecBody,
) -> PublicMovie:
    """Set the preferred codecs for a movie. Same semantics as preferred-quality."""
    _validate_option_names(
        body.preferred_codec,
        {opt.name for opt in MiraMediaConfig().indexers.codec_options if opt.enabled},
        "codec",
    )
    movie = await movie_service.set_movie_preferred_codec(
        movie=movie, preferred_codec=body.preferred_codec
    )
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.post(
    "/{movie_id}/subtitle-languages",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_subtitle_languages(
    movie: movie_dep,
    movie_service: movie_service_dep,
    subtitle_languages: Annotated[list[str] | None, Query()] = None,
) -> PublicMovie:
    """
    Set the subtitle languages for a movie. Pass None to use the global default.
    """
    movie = await movie_service.set_movie_subtitle_languages(
        movie=movie, subtitle_languages=subtitle_languages
    )
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.post(
    "/{movie_id}/continuous-download",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_continuous_download(
    movie: movie_dep,
    movie_service: movie_service_dep,
    continuous_download: Annotated[bool | None, Query()] = None,
) -> PublicMovie:
    """
    Set continuous download for a movie. True/False to override, None to use global default.
    """
    movie = await movie_service.set_movie_continuous_download(
        movie=movie, continuous_download=continuous_download
    )
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.post(
    "/{movie_id}/skip",
    dependencies=[Depends(current_superuser)],
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_skipped(
    movie: movie_dep,
    movie_service: movie_service_dep,
    skipped: Annotated[bool, Query()] = True,
) -> None:
    """
    Set the skipped status for a movie.
    """
    await movie_service.set_movie_skipped(movie_id=movie.id, skipped=skipped)


@router.post(
    "/{movie_id}/metadata",
    dependencies=[Depends(current_superuser)],
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def update_movie_metadata(
    movie: movie_dep,
    movie_service: movie_service_dep,
) -> PublicMovie:
    """
    Update a movie's metadata. Uses the best available enabled provider,
    cross-referencing via IMDb ID if the original provider is unavailable.
    """
    await movie_service.refresh_metadata_with_fallback(movie)
    movie = await movie_service.get_movie_by_id(movie.id)
    return await movie_service.get_public_movie_by_id(movie=movie)


@router.get("/{movie_id}/files")
@token_scope(SCOPE_LIBRARY_READ)
async def get_movie_files_by_movie_id(
    movie_service: movie_service_dep, movie: movie_dep
) -> list[PublicMovieFile]:
    """
    Get files associated with a specific movie.
    """
    return await movie_service.get_public_movie_files(movie=movie)


@router.get("/{movie_id}/torrents")
@token_scope(SCOPE_LIBRARY_READ)
async def get_a_movies_torrents(
    movie: movie_dep, movie_service: movie_service_dep
) -> list[RichTorrent]:
    """
    Get torrents associated with a specific movie.
    """
    return await movie_service.get_torrents_for_movie(movie=movie)


@router.delete(
    "/{movie_id}/files/{file_id}",
    dependencies=[Depends(current_superuser)],
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_movie_file(
    movie: movie_dep,
    movie_service: movie_service_dep,
    file_id: UUID,
    delete_from_disk: Annotated[bool, Query()] = True,
    block_source: Annotated[bool, Query()] = False,
) -> None:
    """Delete a specific file for a movie, addressed by its surrogate id.
    Missing files return 204 (idempotent)."""

    async def delete() -> None:
        await movie_service.delete_movie_file(
            movie=await movie_service.get_movie_by_id(movie.id),
            file_id=file_id,
            delete_from_disk=delete_from_disk,
            block_source=block_source,
        )

    await mutate_media_files(
        movie_service.movie_repository.db, "movie", [movie.id], delete
    )


@router.post(
    "/{movie_id}/prune-exempt",
    dependencies=[Depends(current_superuser)],
    status_code=status.HTTP_204_NO_CONTENT,
)
@token_scope(SCOPE_LIBRARY_WRITE)
async def set_movie_prune_exempt(
    movie: movie_dep,
    movie_service: movie_service_dep,
    prune_exempt: Annotated[bool, Query()],
) -> None:
    await movie_service.movie_repository.update_movie_prune_exempt(
        movie.id, prune_exempt
    )
