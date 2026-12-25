from typing import Annotated

from fastapi import Depends

from miramedia.movies.dependencies import movie_service_dep
from miramedia.shows.dependencies import show_service_dep
from miramedia.subtitles.service import SubtitleService


def get_subtitle_service(
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> SubtitleService:
    return SubtitleService(show_service=show_service, movie_service=movie_service)


subtitle_service_dep = Annotated[SubtitleService, Depends(get_subtitle_service)]
