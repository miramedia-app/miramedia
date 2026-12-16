from abc import ABC, abstractmethod

from miramedia.prune.eligibility import PruneCandidate


class AbstractPruneBackend(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    async def apply(self, candidate: PruneCandidate) -> None: ...
