from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from miramedia.auth.db import User
from miramedia.exceptions import ConflictError, NotFoundError
from miramedia.saved_views.models import SavedView
from miramedia.saved_views.schemas import SavedViewCreate

MAX_VIEWS_PER_LIST = 50


class SavedViewService:
    """Views of one user. Each query has the user, so nobody reaches another view."""

    def __init__(self, db: AsyncSession, user_id: UUID) -> None:
        self.db = db
        self.user_id = user_id

    async def list_views(self, list_name: str) -> Sequence[SavedView]:
        rows = await self.db.scalars(
            select(SavedView)
            .where(SavedView.user_id == self.user_id, SavedView.list_name == list_name)
            .order_by(func.lower(SavedView.name))
        )
        return rows.all()

    async def save(self, data: SavedViewCreate) -> SavedView:
        # The lock on the user row keeps the limit and the names in parallel requests.
        await self.db.execute(
            select(User.id).where(User.id == self.user_id).with_for_update()
        )
        views = await self.list_views(data.list_name)
        same = next((v for v in views if v.name.lower() == data.name.lower()), None)
        if same is not None:
            if not data.replace:
                raise ConflictError(_taken(data.name))
            same.name, same.query = data.name, data.query
            await self.db.flush()
            return same
        if len(views) >= MAX_VIEWS_PER_LIST:
            msg = f"A list can have at most {MAX_VIEWS_PER_LIST} saved views"
            raise ConflictError(msg)
        view = SavedView(
            user_id=self.user_id,
            list_name=data.list_name,
            name=data.name,
            query=data.query,
        )
        self.db.add(view)
        await self.db.flush()
        return view

    async def rename(self, view_id: UUID, name: str) -> SavedView:
        view = await self._own(view_id)
        view.name = name
        try:
            await self.db.flush()
        except IntegrityError as exc:
            raise ConflictError(_taken(name)) from exc
        return view

    async def delete(self, view_id: UUID) -> None:
        await self.db.delete(await self._own(view_id))

    async def _own(self, view_id: UUID) -> SavedView:
        view = await self.db.scalar(
            select(SavedView).where(
                SavedView.id == view_id, SavedView.user_id == self.user_id
            )
        )
        if view is None:
            msg = "Saved view not found"
            raise NotFoundError(msg)
        return view


def _taken(name: str) -> str:
    return f"A saved view with the name {name!r} already exists"
