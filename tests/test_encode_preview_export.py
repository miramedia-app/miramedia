from __future__ import annotations

import asyncio
import csv
import io
from types import SimpleNamespace
from uuid import uuid4

import pytest

from miramedia.encode import preview_service
from miramedia.encode.preflight_schemas import PreflightItem
from miramedia.encode.preview_export import COLUMNS, preview_csv
from miramedia.exceptions import ConflictError


def _item(**facts) -> PreflightItem:
    return PreflightItem.model_validate(
        {
            "kind": "movie",
            "file_id": uuid4(),
            "disposition": "would_encode",
            "caveats": ["audio_channels_unknown"],
            **facts,
        }
    )


def test_csv_has_stored_facts_and_no_formula() -> None:
    probed = {
        "video_codec": "=HYPERLINK(1)",
        "height": 1080,
        "hdr": False,
        "source": "mediainfo",
    }
    full = _item(probed=probed, hardlink_count=2, embedded_subtitles=0)
    rows = list(csv.DictReader(io.StringIO(preview_csv([full, _item()]))))

    assert tuple(rows[0]) == COLUMNS
    assert rows[0]["file_id"] == str(full.file_id)
    assert rows[0]["video_codec"] == "'=HYPERLINK(1)"
    assert rows[0]["hdr"] == "false"
    assert rows[0]["hardlink_count"] == "2"
    assert rows[0]["embedded_subtitles"] == "0"
    assert rows[1]["hdr"] == ""
    assert rows[1]["embedded_subtitles"] == ""


@pytest.mark.parametrize(
    ("engine", "wrapper"), [(None, "running"), ("completed", "expired")]
)
def test_export_needs_a_finished_report(monkeypatch, engine, wrapper) -> None:
    service = preview_service.EncodePreviewService(None)

    async def header(_owner, _preview):
        return SimpleNamespace(engine_status=engine, wrapper_status=wrapper)

    monkeypatch.setattr(service, "get_header", header)
    with pytest.raises(ConflictError):
        asyncio.run(service.export_csv(uuid4(), uuid4()))
