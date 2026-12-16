from typing import Literal

from miramedia.prune.service import PruneService


async def run_prune(trigger: Literal["scheduled", "manual"] = "scheduled") -> None:
    await PruneService().run_once(trigger=trigger)
