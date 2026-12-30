"""Versioned observations of the existing screening policy, never enforcement."""

import re
import unicodedata
from collections.abc import Iterator
from itertools import islice
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from miramedia.feeds.bind import matches_bound_file
from miramedia.torrents.inspection import (
    MIN_MEANINGFUL_VIDEO_BYTES,
    TorrentFile,
    has_meaningful_video,
    suspicious_payload_files,
)
from miramedia.torrents.parsing import (
    is_archive_file,
    is_sample_or_extra,
    is_video_file,
    parse_release,
)

RULE_VERSION = 1
_MAX_NAMES = 20
_SENSITIVE = re.compile(
    r"(?:https?:|magnet:|www\.|pass(?:key|word)|api[ ._-]?key|rsskey|torrent_pass|"
    r"token|auth|secret|bearer|[a-zA-Z0-9_-]{32,}|[\\:@?&#%<>|=])",
    re.IGNORECASE,
)


class PayloadEvidence(BaseModel):
    """Only aggregate facts and derived labels. No paths, hashes or private titles."""

    model_config = ConfigDict(frozen=True, strict=True)
    known: bool
    count: int = Field(ge=0)
    meaningful_video: bool
    video_bytes: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    suspicious_count: int = Field(ge=0)
    archive_count: int = Field(ge=0)
    episode_count: int = Field(ge=0)
    conflicting_years: bool
    disguised: bool
    binding_conflict: bool = False
    category: Literal[
        "unknown",
        "movie",
        "episode",
        "episode_pack",
        "executable",
        "archive",
        "disguised",
    ] = "unknown"
    confidence: Literal["unknown", "low", "high"] = "unknown"
    reason_codes: list[str] = Field(default_factory=list)
    rules_version: int = RULE_VERSION
    video_basenames: list[str] = Field(default_factory=list, max_length=_MAX_NAMES)

    @property
    def review(self) -> bool:
        return self.conflicting_years or self.binding_conflict


def _classify(facts: PayloadEvidence) -> PayloadEvidence:
    if not facts.known or not facts.count:
        return PayloadEvidence(
            known=False,
            count=0,
            meaningful_video=False,
            video_bytes=0,
            total_bytes=0,
            suspicious_count=0,
            archive_count=0,
            episode_count=0,
            conflicting_years=False,
            disguised=False,
            reason_codes=["metadata_unknown"],
        )
    reasons: list[str] = []
    category = "unknown"
    if facts.disguised:
        category = "disguised"
        reasons.append("disguised_file")
    elif facts.meaningful_video:
        category = "movie"
        if facts.episode_count:
            category = "episode_pack" if facts.episode_count > 1 else "episode"
        if facts.suspicious_count:
            reasons.append("suspicious_side_file")
    elif facts.suspicious_count:
        category = "executable"
        reasons.append("executable_payload")
    elif facts.archive_count:
        category = "archive"
        reasons.append("archive_without_video")
    if not facts.meaningful_video:
        reasons.append("no_meaningful_video")
    if facts.conflicting_years:
        reasons.append("conflicting_years")
    if facts.binding_conflict:
        reasons.append("binding_conflict")
    uncertain = (
        facts.review
        or not facts.total_bytes
        or category == "unknown"
        or (facts.meaningful_video and facts.video_bytes * 2 < facts.total_bytes)
    )
    return facts.model_copy(
        update={
            "rules_version": RULE_VERSION,
            "category": category,
            "confidence": "low" if uncertain else "high",
            "reason_codes": reasons,
            "video_basenames": [] if facts.review else facts.video_basenames,
        }
    )


def _video_names(files: list[TorrentFile]) -> Iterator[str]:
    for item in files:
        if not is_video_file(item.path):
            continue
        if item.size < MIN_MEANINGFUL_VIDEO_BYTES and is_sample_or_extra(item.path):
            continue
        name = unicodedata.normalize("NFKC", item.path.name)
        if (
            not 1 <= len(name) <= 128
            or item.path.is_absolute()
            or ".." in item.path.parts
            or _SENSITIVE.search(str(item.path))
            or _SENSITIVE.search(name)
            or not name.isprintable()
            or "/" in name
        ):
            continue
        yield name


def summarize(
    files: list[TorrentFile] | None, *, disguised: bool = False
) -> PayloadEvidence:
    """Use manifest metadata only. The completion gate supplies a trusted disk verdict."""
    rows = files or []
    years: set[int] = set()
    episodes = 0
    meaningful = has_meaningful_video(rows) and not disguised
    if meaningful:
        for name in islice(_video_names(rows), _MAX_NAMES):
            try:
                parsed = parse_release(name)
            except (TypeError, ValueError, AttributeError, IndexError):
                continue
            if isinstance(parsed.year, int):
                years.add(parsed.year)
            if parsed.seasons or parsed.episodes:
                episodes += max(1, len(parsed.episodes))
    return _classify(
        PayloadEvidence(
            known=bool(rows),
            count=len(rows),
            meaningful_video=meaningful,
            video_bytes=sum(max(0, f.size) for f in rows if is_video_file(f.path)),
            total_bytes=sum(max(0, f.size) for f in rows),
            suspicious_count=len(suspicious_payload_files(rows)),
            archive_count=sum(is_archive_file(f.path) for f in rows),
            episode_count=episodes,
            conflicting_years=len(years) > 1,
            disguised=disguised,
        )
    )


def with_public_names(
    evidence: PayloadEvidence,
    files: list[TorrentFile],
    *,
    name: str,
    year: int | None,
    media_type: str,
    retain: bool = False,
) -> PayloadEvidence:
    """Check the existing binding against file names. Never select a different ID."""
    if not evidence.meaningful_video or evidence.review:
        return evidence
    names: list[str] = []
    for basename in islice(_video_names(files), _MAX_NAMES):
        if not matches_bound_file(
            basename, name=name, year=year, media_type=media_type
        ):
            return _classify(evidence.model_copy(update={"binding_conflict": True}))
        if retain:
            names.append(basename.casefold()[:128])
    return evidence.model_copy(update={"video_basenames": names})


def reclassify(stored: dict | None) -> PayloadEvidence:
    """A rule change can only consume facts actually retained by an earlier version."""
    try:
        evidence = PayloadEvidence.model_validate(stored)
    except ValidationError:
        return summarize(None)
    return _classify(evidence)
