from miramedia.config import MiraMediaConfig
from miramedia.prune.backends.abstract import AbstractPruneBackend
from miramedia.prune.backends.native import NativePruneBackend


def iter_backends(cfg: MiraMediaConfig) -> list[AbstractPruneBackend]:
    return [NativePruneBackend(cfg)]
