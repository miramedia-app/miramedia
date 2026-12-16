from typing import Annotated

from fastapi import Depends

from miramedia.database import DbSessionDependency
from miramedia.encode.preview_service import EncodePreviewService
from miramedia.encode.service import EncodeService


def get_encode_service(db: DbSessionDependency) -> EncodeService:
    return EncodeService(db)


def get_encode_preview_service(db: DbSessionDependency) -> EncodePreviewService:
    return EncodePreviewService(db)


encode_service_dep = Annotated[EncodeService, Depends(get_encode_service)]
encode_preview_service_dep = Annotated[
    EncodePreviewService, Depends(get_encode_preview_service)
]
