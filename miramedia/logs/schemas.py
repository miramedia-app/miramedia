from datetime import datetime
from uuid import UUID

from pydantic import ConfigDict

from miramedia.core.schemas import ResponseModel


class ActivityLogRead(ResponseModel):
    id: UUID
    timestamp: datetime
    level: str
    module: str
    message: str
    correlation_id: str | None = None
    extra: dict | None = None

    model_config = ConfigDict(from_attributes=True)


class PaginatedResponse[T](ResponseModel):
    items: list[T]
    total: int
    offset: int
    limit: int
