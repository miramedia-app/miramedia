from typing import Annotated

from fastapi import Depends

from miramedia.prune.service import PruneService


def get_prune_service() -> PruneService:
    return PruneService()


prune_service_dep = Annotated[PruneService, Depends(get_prune_service)]
