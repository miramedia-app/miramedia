import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from miramedia.core.schemas import ResponseModel

# Fields that a self-service update never writes to the account row.
_PRIVILEGED_FIELDS = {
    "id",
    "is_superuser",
    "is_active",
    "is_verified",
    "oauth_accounts",
    "current_password",
    "movie_libraries",
    "show_libraries",
}


LibraryNames = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=255)]], Field(max_length=100)
]


class _CreateUpdateDictModel(BaseModel):
    def create_update_dict(self) -> dict[str, Any]:
        """Fields the caller set, without privileged ones (self-service)."""
        return self.model_dump(exclude_unset=True, exclude=_PRIVILEGED_FIELDS)

    def create_update_dict_superuser(self) -> dict[str, Any]:
        """Fields the caller set, including privileged ones (admin)."""
        return self.model_dump(exclude_unset=True, exclude={"id"})


class UserRead(_CreateUpdateDictModel, ResponseModel):
    id: uuid.UUID
    email: EmailStr
    is_active: bool = True
    is_superuser: bool = False
    is_verified: bool = False
    last_login_at: datetime | None = None
    # ``None`` means each library.
    movie_libraries: list[str] | None = None
    show_libraries: list[str] | None = None

    model_config = ConfigDict(from_attributes=True)


class UserCreate(_CreateUpdateDictModel):
    email: EmailStr
    password: str
    is_active: bool | None = True
    is_superuser: bool | None = False
    is_verified: bool | None = False


class UserUpdate(_CreateUpdateDictModel):
    password: str | None = None
    email: EmailStr | None = None
    is_active: bool | None = None
    is_superuser: bool | None = None
    is_verified: bool | None = None
    # ``None`` means each library. A superuser always sees each library.
    movie_libraries: LibraryNames | None = None
    show_libraries: LibraryNames | None = None


class OwnUserUpdate(UserUpdate):
    """``PATCH /users/me``: a new email or password needs the current password."""

    current_password: str | None = None


class SetupStatus(ResponseModel):
    setup_required: bool


class SetupRequest(BaseModel):
    email: EmailStr
    password: str


class AuthMetadata(ResponseModel):
    oauth_providers: list[str]
    allow_registration: bool = False
    password_login: bool = True
    # False when a request for a reset email has no effect.
    password_reset: bool = False
