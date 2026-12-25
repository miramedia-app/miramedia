from typing import Literal

from miramedia.prune.replaced import delete_old_replaced
from miramedia.prune.service import PruneService


async def run_prune(trigger: Literal["scheduled", "manual"] = "scheduled") -> None:
    await PruneService().run_once(trigger=trigger)
    if trigger == "scheduled":
        await delete_old_replaced()
