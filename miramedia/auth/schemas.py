import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, EmailStr

from miramedia.core.schemas import ResponseModel

# Fields a user may not set on their own account (register, PATCH /users/me).
_PRIVILEGED_FIELDS = {
    "id",
    "is_superuser",
    "is_active",
    "is_verified",
    "oauth_accounts",
}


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


class SetupStatus(ResponseModel):
    setup_required: bool


class SetupRequest(BaseModel):
    email: EmailStr
    password: str


class AuthMetadata(ResponseModel):
    oauth_providers: list[str]
    allow_registration: bool = False
    password_login: bool = True
