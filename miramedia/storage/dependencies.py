from typing import Annotated

from fastapi import Depends

from miramedia.database import DbSessionDependency
from miramedia.movies.dependencies import movie_repository_dep, movie_service_dep
from miramedia.shows.dependencies import show_repository_dep, show_service_dep
from miramedia.storage.repairs import StorageRepairService
from miramedia.storage.repository import StorageHealthRepository
from miramedia.storage.service import StorageHealthService
from miramedia.torrents.dependencies import torrent_service_dep


def get_storage_health_service(
    db_session: DbSessionDependency,
    show_repository: show_repository_dep,
    movie_repository: movie_repository_dep,
) -> StorageHealthService:
    return StorageHealthService(
        db_session,
        show_repository=show_repository,
        movie_repository=movie_repository,
        repository=StorageHealthRepository(db_session),
    )


storage_health_service_dep = Annotated[
    StorageHealthService, Depends(get_storage_health_service)
]


def get_storage_repair_service(
    health: storage_health_service_dep,
    torrent_service: torrent_service_dep,
    show_service: show_service_dep,
    movie_service: movie_service_dep,
) -> StorageRepairService:
    return StorageRepairService(health, torrent_service, show_service, movie_service)


storage_repair_service_dep = Annotated[
    StorageRepairService, Depends(get_storage_repair_service)
]
