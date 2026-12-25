"""The rule of quality upgrades: which release is better than the files on disk."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, NamedTuple, Protocol

from miramedia.torrents.schemas import Quality

if TYPE_CHECKING:
    from miramedia.config import MiraMediaConfig
    from miramedia.indexers.config import QualityOption
    from miramedia.indexers.schemas import IndexerQueryResult

# A better release appears seldom, so one search each day is sufficient.
UPGRADE_CHECK_INTERVAL = timedelta(hours=24)

_QUALITY_ORDINALS: dict[Quality, int] = {
    Quality.uhd: 4,
    Quality.fullhd: 3,
    Quality.hd: 2,
    Quality.sd: 1,
    Quality.unknown: 0,
}
_HDR_TITLE = re.compile(
    r"(?<![a-z0-9])(hdr(10(\+|plus|p)?)?|dv|dovi|dolby[ ._]?vision|hlg)(?![a-z0-9])",
    re.IGNORECASE,
)
_CODEC_TITLE = re.compile(
    r"(?<![a-z0-9])(?:(?P<h265>hevc|[hx][ ._]?265)|(?P<av1>av1))(?![a-z0-9])",
    re.IGNORECASE,
)
_NEW_CODECS = frozenset({"h265", "av1"})
# Each variant that ``UpgradeRule.variant`` can give. Others are different cuts.
UPGRADE_VARIANTS = frozenset({"", "hdr", "h265", "av1", "hdr-h265", "hdr-av1"})


class Grade(NamedTuple):
    """Compared from left to right. More is better."""

    resolution: int
    hdr: bool
    new_codec: bool


class LibraryFile(Protocol):
    @property
    def quality(self) -> Quality: ...
    @property
    def codec(self) -> str: ...
    @property
    def hdr(self) -> bool: ...
    @property
    def variant(self) -> str: ...


class UpgradableTitle(Protocol):
    @property
    def quality_upgrades(self) -> bool | None: ...
    @property
    def upgrade_until_quality(self) -> str | None: ...
    @property
    def quality_upgrade_checked_at(self) -> datetime | None: ...


def quality_ordinal(quality: Quality) -> int:
    """Return the stable resolution ladder ordinal (higher = better)."""
    return _QUALITY_ORDINALS[quality]


def quality_option_name_to_quality(option_name: str) -> Quality | None:
    """Map an indexer quality option display name to a Quality bucket."""
    lowered = option_name.lower()
    if "4k" in lowered or "uhd" in lowered:
        return Quality.uhd
    if "1080" in lowered or "full hd" in lowered or "fullhd" in lowered:
        return Quality.fullhd
    if "720" in lowered or lowered.strip() == "hd":
        return Quality.hd
    if "sd" in lowered or "480" in lowered or "576" in lowered:
        return Quality.sd
    return None


def resolve_upgrade_cutoff_quality(
    *,
    title_cutoff_name: str | None,
    global_cutoff_name: str | None,
    quality_options: Iterable[QualityOption],
) -> Quality:
    """Resolve the upgrade-until cutoff bucket from explicit names or defaults."""
    enabled = (option.name for option in quality_options if option.enabled)
    for name in (title_cutoff_name, global_cutoff_name, *enabled):
        if name and (quality := quality_option_name_to_quality(name)) is not None:
            return quality
    return Quality.fullhd


def _release_codec(title: str) -> str:
    match = _CODEC_TITLE.search(title)
    return (match.lastgroup or "") if match else ""


@dataclass(frozen=True, slots=True)
class UpgradeRule:
    """``codec_hdr`` also compares HDR and the codec at the same resolution."""

    cutoff: Quality
    codec_hdr: bool = False

    def best(self, files: Iterable[LibraryFile]) -> Grade | None:
        """The best file. ``None`` when no resolution is known."""
        return max(
            (
                self._grade(
                    file.quality,
                    # Without a codec nobody examined the file, so do not judge it.
                    hdr=file.hdr or not file.codec,
                    new_codec=file.codec in _NEW_CODECS or not file.codec,
                )
                for file in files
                if file.quality is not Quality.unknown
            ),
            default=None,
        )

    def satisfied(self, best: Grade) -> bool:
        return best >= self._grade(self.cutoff, hdr=True, new_codec=True)

    def variant(
        self, release: IndexerQueryResult, files: Iterable[LibraryFile]
    ) -> str | None:
        """The variant that keeps both files. ``None`` when a file has that place."""
        used = {file.variant for file in files if file.quality == release.quality}
        if "" not in used:
            return ""
        parts = (
            "hdr" if _HDR_TITLE.search(release.title) else "",
            _release_codec(release.title),
        )
        variant = "-".join(part for part in parts if part)
        return variant if self.codec_hdr and variant not in used else None

    def better(
        self,
        results: Iterable[IndexerQueryResult],
        best: Grade,
        files: Iterable[LibraryFile],
    ) -> list[IndexerQueryResult]:
        """The releases that are better than ``best`` and not above the cutoff."""
        files = list(files)
        limit = quality_ordinal(self.cutoff)
        return [
            result
            for result in results
            if quality_ordinal(result.quality) <= limit
            and self._grade(
                result.quality,
                hdr=_HDR_TITLE.search(result.title) is not None,
                new_codec=bool(_release_codec(result.title)),
            )
            > best
            and self.variant(result, files) is not None
        ]

    def _grade(self, quality: Quality, *, hdr: bool, new_codec: bool) -> Grade:
        return Grade(
            quality_ordinal(quality),
            self.codec_hdr and hdr,
            self.codec_hdr and new_codec,
        )


def upgrade_rule(
    title: UpgradableTitle, config: MiraMediaConfig, *, enabled: bool
) -> UpgradeRule | None:
    """The rule of a title, or ``None`` when upgrades are off for it.

    ``enabled`` is the global switch. The value of the title wins.
    """
    override = title.quality_upgrades
    if not (enabled if override is None else override):
        return None
    return UpgradeRule(
        cutoff=resolve_upgrade_cutoff_quality(
            title_cutoff_name=title.upgrade_until_quality,
            global_cutoff_name=config.misc.upgrade_until_quality,
            quality_options=config.indexers.quality_options,
        ),
        codec_hdr=config.misc.quality_upgrades_codec_hdr,
    )


def checked_recently(title: UpgradableTitle) -> bool:
    checked = title.quality_upgrade_checked_at
    return checked is not None and datetime.now(UTC) - checked < UPGRADE_CHECK_INTERVAL
