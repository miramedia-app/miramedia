from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status

from miramedia.auth.token_scopes import (
    SCOPE_LIBRARY_READ,
    SCOPE_LIBRARY_WRITE,
    token_scope,
)
from miramedia.auth.users import CurrentUserDep
from miramedia.database import DbSessionDependency
from miramedia.saved_views.schemas import (
    ListName,
    SavedViewCreate,
    SavedViewRead,
    SavedViewRename,
)
from miramedia.saved_views.service import SavedViewService

router = APIRouter(prefix="/saved-views", tags=["saved-views"])


def _service(db: DbSessionDependency, user: CurrentUserDep) -> SavedViewService:
    return SavedViewService(db, user.id)


ServiceDep = Annotated[SavedViewService, Depends(_service)]


@router.get("")
@token_scope(SCOPE_LIBRARY_READ)
async def list_saved_views(
    service: ServiceDep, list_name: Annotated[ListName, Query()]
) -> list[SavedViewRead]:
    rows = await service.list_views(list_name)
    return [SavedViewRead.model_validate(row, from_attributes=True) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
@token_scope(SCOPE_LIBRARY_WRITE)
async def save_view(service: ServiceDep, data: SavedViewCreate) -> SavedViewRead:
    return SavedViewRead.model_validate(await service.save(data), from_attributes=True)


@router.patch("/{view_id}")
@token_scope(SCOPE_LIBRARY_WRITE)
async def rename_saved_view(
    service: ServiceDep, view_id: UUID, data: SavedViewRename
) -> SavedViewRead:
    view = await service.rename(view_id, data.name)
    return SavedViewRead.model_validate(view, from_attributes=True)


@router.delete("/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
@token_scope(SCOPE_LIBRARY_WRITE)
async def delete_saved_view(service: ServiceDep, view_id: UUID) -> None:
    await service.delete(view_id)
