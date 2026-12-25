"""CSV of one stored preview report. It has stored facts only, and no path."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

from miramedia.encode.preflight_schemas import PreflightItem

COLUMNS = (
    "kind",
    "file_id",
    "disposition",
    "mismatch_reason",
    "source_size_bytes",
    "hardlink_count",
    "embedded_subtitles",
    "video_codec",
    "audio_codec",
    "container",
    "height",
    "hdr",
    "probe_source",
    "error_class",
    "caveats",
)


def _cell(value: object) -> object:
    if value is None:
        return ""
    # A spreadsheet runs a text that starts with one of these as a formula.
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


def preview_csv(items: Iterable[PreflightItem]) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for item in items:
        probed = item.probed
        writer.writerow(
            map(
                _cell,
                (
                    item.kind,
                    str(item.file_id),
                    item.disposition,
                    item.mismatch_reason,
                    item.source_size_bytes,
                    item.hardlink_count,
                    item.embedded_subtitles,
                    probed and probed.video_codec,
                    probed and probed.audio_codec,
                    probed and probed.container,
                    probed and probed.height,
                    probed and str(probed.hdr).lower(),
                    probed and probed.source,
                    item.error_class,
                    " ".join(item.caveats),
                ),
            )
        )
    return out.getvalue()
