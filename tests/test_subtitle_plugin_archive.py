"""Archive-mode and content-mode downloads in the Provider-Hub adapter (offline)."""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import zipfile
from typing import Any, ClassVar

import pytest
from babelfish import Language

from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
)
from miramedia.subtitles.plugins.adapter import (
    PluginProvider,
    build_plugin_provider,
)
from miramedia.subtitles.plugins.vendored import isubtitles, subf2m, tvsubtitles

_SRT = b"1\n00:00:01,000 --> 00:00:02,000\nHello\n\n"


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buffer.getvalue()


def _archive_out(raw: bytes, **extra: Any) -> dict[str, Any]:
    return {
        "archive_b64": base64.b64encode(raw).decode("ascii"),
        "archive_sha256": hashlib.sha256(raw).hexdigest(),
        **extra,
    }


class _FakeHub:
    """Hub-v1 plugin double: ``download`` returns ``next_out`` and records args."""

    next_out: ClassVar[Any] = None
    decision: ClassVar[Any] = {"member": None, "decision": "defer"}
    calls: list[tuple[Any, ...]]

    def __init__(self) -> None:
        self.calls = []

    def search(self, *_a: object) -> list[dict[str, Any]]:
        return []

    def download(self, payload: Any, language: Any, config: Any) -> Any:
        self.calls.append(("download", payload, language, config))
        return type(self).next_out

    def select_archive_member(
        self, payload: Any, language: Any, members: list[str], config: Any
    ) -> Any:
        self.calls.append(("select", payload, language, list(members), config))
        return type(self).decision


class _FakeHubNoSelector:
    next_out: ClassVar[Any] = None

    def download(self, *_a: object) -> Any:
        return type(self).next_out


def _provider(hub_cls: type = _FakeHub) -> PluginProvider:
    provider = build_plugin_provider("fakehub", hub_cls, ["eng"])()
    provider._impl = hub_cls()
    return provider


def _download(
    out: Any,
    *,
    payload: dict[str, Any] | None = None,
    hub_cls: type = _FakeHub,
) -> tuple[PluginProvider, Any]:
    hub_cls.next_out = out
    provider = _provider(hub_cls)
    result = {
        "id": "x",
        "language": {"alpha3": "eng", "alpha2": "en", "hi": False, "forced": False},
        "provider_payload": payload or {},
    }
    subtitle = provider.subtitle_class(Language("eng"), result)
    provider.download_subtitle(subtitle)
    return provider, subtitle


class TestContentMode:
    def test_content_mode_sets_content_with_fixed_line_endings(self) -> None:
        out = {"content_b64": base64.b64encode(_SRT.replace(b"\n", b"\r\n")).decode()}
        _, subtitle = _download(out)
        assert subtitle.content == _SRT

    def test_plugin_encoding_is_ignored_and_subliminal_detects_it(self) -> None:
        legacy = "1\n00:00:01,000 --> 00:00:02,000\ncaf\xe9 cr\xe8me\n\n".encode(
            "cp1252"
        )
        out = {
            "content_b64": base64.b64encode(legacy).decode(),
            "encoding": "utf-16",
            "empty": False,
        }
        _, subtitle = _download(out)
        assert subtitle.content == legacy
        assert "caf\xe9 cr\xe8me" in subtitle.text

    def test_empty_and_missing_content_leave_subtitle_unset(self) -> None:
        assert _download({"empty": True, "content_b64": ""})[1].content is None
        assert _download(None)[1].content is None

    def test_oversized_content_is_refused(self) -> None:
        big = b"x" * (MAX_SUBTITLE_MEMBER_BYTES + 1)
        out = {"content_b64": base64.b64encode(big).decode()}
        assert _download(out)[1].content is None

    def test_language_is_passed_as_dict(self) -> None:
        provider, _ = _download({"content_b64": base64.b64encode(_SRT).decode()})
        call = provider._impl.calls[0]
        assert call[2] == {
            "alpha3": "eng",
            "alpha2": "en",
            "hi": False,
            "forced": False,
        }
        assert call[3] == {}


class TestArchiveIntegrity:
    def test_sha256_mismatch_is_rejected(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        raw = _zip({"a.srt": _SRT})
        out = _archive_out(raw, member="a.srt")
        out["archive_sha256"] = hashlib.sha256(b"other").hexdigest()
        with caplog.at_level(logging.WARNING):
            assert _download(out)[1].content is None
        assert "sha256" in caplog.text

    def test_missing_sha256_is_rejected(self) -> None:
        out = _archive_out(_zip({"a.srt": _SRT}))
        del out["archive_sha256"]
        assert _download(out)[1].content is None

    def test_uppercase_sha256_is_accepted(self) -> None:
        out = _archive_out(_zip({"a.srt": _SRT}), member="a.srt")
        out["archive_sha256"] = out["archive_sha256"].upper()
        assert _download(out)[1].content == _SRT

    def test_non_archive_bytes_are_rejected(self) -> None:
        assert _download(_archive_out(b"<html>nope</html>"))[1].content is None

    def test_undecodable_base64_is_rejected(self) -> None:
        out = {"archive_b64": "!!!not base64!!!", "archive_sha256": "0" * 64}
        assert _download(out)[1].content is None

    @pytest.mark.parametrize(
        ("magic", "label"),
        [
            (b"Rar!\x1a\x07\x00" + b"\x00" * 32, "rar"),
            (b"7z\xbc\xaf\x27\x1c" + b"\x00" * 32, "7z"),
        ],
    )
    def test_rar_and_7z_are_refused_with_warning(
        self, magic: bytes, label: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING):
            assert _download(_archive_out(magic, episode=1))[1].content is None
        assert label in caplog.text
        assert "only zip is supported" in caplog.text


class TestMemberSelection:
    def test_member_hint_is_used(self) -> None:
        raw = _zip({"a.srt": b"A\n", "b.srt": _SRT})
        assert _download(_archive_out(raw, member="b.srt"))[1].content == _SRT

    def test_hint_not_in_archive_falls_back_to_single_member(self) -> None:
        raw = _zip({"only.srt": _SRT, "readme.txt": b"hi"})
        assert _download(_archive_out(raw, member="missing.srt"))[1].content == _SRT

    def test_hint_not_in_archive_with_ambiguity_yields_nothing(self) -> None:
        raw = _zip({"a.srt": b"A\n", "b.srt": b"B\n"})
        assert _download(_archive_out(raw, member="missing.srt"))[1].content is None

    def test_single_subtitle_member_is_picked(self) -> None:
        raw = _zip({"x.srt": _SRT, "x.nfo": b"info"})
        assert _download(_archive_out(raw, episode=None))[1].content == _SRT

    def test_episode_pick_among_several_members(self) -> None:
        raw = _zip(
            {
                "Show.S01E01.srt": b"one\n",
                "Show.S01E02.srt": _SRT,
                "Show.S01E03.srt": b"three\n",
            }
        )
        assert _download(_archive_out(raw, episode=2))[1].content == _SRT

    def test_episode_string_hint_and_payload_season(self) -> None:
        raw = _zip({"Show.S01E02.srt": b"s1\n", "Show.S02E02.srt": _SRT})
        by_string = _download(_archive_out(raw, episode="S02E02"))[1].content
        by_payload = _download(_archive_out(raw, episode=2), payload={"season": 2})[
            1
        ].content
        assert by_string == _SRT
        assert by_payload == _SRT

    def test_no_member_for_requested_episode_yields_nothing(self) -> None:
        raw = _zip({"Show.S01E01.srt": b"one\n", "Show.S01E03.srt": b"three\n"})
        assert _download(_archive_out(raw, episode=2))[1].content is None

    def test_single_member_for_other_episode_is_not_accepted(self) -> None:
        raw = _zip({"Show.S01E05.srt": _SRT})
        assert _download(_archive_out(raw, episode=2))[1].content is None

    def test_several_members_without_episode_yields_nothing(self) -> None:
        raw = _zip({"a.srt": b"A\n", "b.srt": b"B\n"})
        assert _download(_archive_out(raw))[1].content is None

    def test_archive_without_subtitle_yields_nothing(self) -> None:
        raw = _zip({"readme.txt": b"hi"})
        assert _download(_archive_out(raw))[1].content is None


class TestSelectMember:
    def _raw(self) -> bytes:
        return _zip({"Show.en.srt": _SRT, "Show.fr.srt": b"fr\n"})

    def test_pin_uses_the_named_member(self) -> None:
        _FakeHub.decision = {"member": "Show.en.srt", "decision": "pin"}
        provider, subtitle = _download(_archive_out(self._raw(), select_member=True))
        assert subtitle.content == _SRT
        select = next(c for c in provider._impl.calls if c[0] == "select")
        assert select[3] == ["Show.en.srt", "Show.fr.srt"]
        assert select[2]["alpha3"] == "eng"

    def test_pin_outranks_the_member_hint_only_when_hint_is_absent(self) -> None:
        _FakeHub.decision = {"member": "Show.en.srt", "decision": "pin"}
        out = _archive_out(self._raw(), select_member=True, member="Show.fr.srt")
        # A hint present in the archive wins: the plugin said it knows the member.
        assert _download(out)[1].content == b"fr\n"

    def test_pin_of_unknown_member_is_rejected(self) -> None:
        _FakeHub.decision = {"member": "nope.srt", "decision": "pin"}
        assert (
            _download(_archive_out(self._raw(), select_member=True))[1].content is None
        )

    def test_defer_falls_back_to_episode_pick(self) -> None:
        _FakeHub.decision = {"member": None, "decision": "defer"}
        raw = _zip({"Show.S01E01.srt": b"one\n", "Show.S01E02.srt": _SRT})
        out = _archive_out(raw, select_member=True, episode=2)
        assert _download(out)[1].content == _SRT

    def test_reject_fails_loud(self, caplog: pytest.LogCaptureFixture) -> None:
        _FakeHub.decision = {"member": None, "decision": "reject"}
        with caplog.at_level(logging.WARNING):
            out = _archive_out(self._raw(), select_member=True)
            assert _download(out)[1].content is None
        assert "rejected" in caplog.text

    def test_invalid_decision_is_rejected(self) -> None:
        _FakeHub.decision = "pin"
        assert (
            _download(_archive_out(self._raw(), select_member=True))[1].content is None
        )

    def test_select_member_without_selector_is_rejected(self) -> None:
        out = _archive_out(self._raw(), select_member=True)
        assert _download(out, hub_cls=_FakeHubNoSelector)[1].content is None


class TestUnsafeAndOversized:
    def test_traversal_member_names_are_never_selected(self) -> None:
        raw = _zip({"../evil.srt": _SRT, "/abs.srt": _SRT, "C:/x.srt": _SRT})
        assert _download(_archive_out(raw))[1].content is None

    def test_traversal_hint_is_rejected_even_when_present(self) -> None:
        raw = _zip({"../evil.srt": _SRT, "ok.srt": b"ok\n"})
        assert _download(_archive_out(raw, member="../evil.srt"))[1].content is None

    def test_safe_member_is_still_found_next_to_traversal_names(self) -> None:
        raw = _zip({"../evil.srt": b"evil\n", "ok.srt": _SRT})
        assert _download(_archive_out(raw))[1].content == _SRT

    def test_oversized_member_is_rejected(self) -> None:
        info = zipfile.ZipInfo("movie.srt")
        info.compress_type = zipfile.ZIP_STORED
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr(info, b"B" * (MAX_SUBTITLE_MEMBER_BYTES + 1))
        out = _archive_out(buffer.getvalue(), member="movie.srt")
        assert _download(out)[1].content is None

    def test_zip_bomb_ratio_is_rejected(self) -> None:
        raw = _zip({"movie.srt": b"A" * (MAX_SUBTITLE_MEMBER_BYTES - 1)})
        assert _download(_archive_out(raw, member="movie.srt"))[1].content is None

    def test_oversized_archive_is_rejected(self) -> None:
        raw = _zip({"a.srt": _SRT}) + b"\x00" * (MAX_SUBTITLE_RESPONSE_BYTES + 1)
        assert _download(_archive_out(raw, member="a.srt"))[1].content is None

    def test_oversized_archive_b64_is_rejected_before_decode(self) -> None:
        huge = "A" * (MAX_SUBTITLE_RESPONSE_BYTES * 2)
        out = {"archive_b64": huge, "archive_sha256": "0" * 64}
        assert _download(out)[1].content is None

    def test_encrypted_member_is_rejected(self) -> None:
        raw = bytearray(_zip({"a.srt": _SRT}))
        # Set the "encrypted" general-purpose flag in both local and central headers.
        for sig in (b"PK\x03\x04", b"PK\x01\x02"):
            idx = raw.index(sig)
            offset = idx + (6 if sig == b"PK\x03\x04" else 8)
            raw[offset] |= 0x1
        assert _download(_archive_out(bytes(raw), member="a.srt"))[1].content is None


class TestVendoredPayloadsEndToEnd:
    """What the real plugins return in archive mode round-trips through the adapter."""

    def test_subf2m_zip_payload(self) -> None:
        raw = _zip({"Show.S01E01.srt": b"one\n", "Show.S01E02.srt": _SRT})
        out = subf2m.build_download_payload(raw, {"season": 1, "episode": 2})
        assert "archive_b64" in out
        assert _download(out)[1].content == _SRT

    def test_isubtitles_zip_payload(self) -> None:
        raw = _zip({"Show.S01E02.srt": _SRT})
        out = isubtitles.extract_download(raw, {"episode": 2})
        assert _download(out)[1].content == _SRT

    def test_tvsubtitles_zip_payload(self) -> None:
        raw = _zip({"Show.S01E02.srt": _SRT})
        out = tvsubtitles.extract_download(raw, {})
        assert _download(out)[1].content == _SRT

    def test_subf2m_rar_payload_is_refused(self) -> None:
        raw = b"Rar!\x1a\x07\x00" + b"\x00" * 32
        out = subf2m.build_download_payload(raw, {"episode": 2})
        assert _download(out)[1].content is None


class _SearchHub:
    seen: ClassVar[list[dict[str, Any]]] = []

    def search(
        self, _video: Any, languages: list[dict[str, Any]], _config: Any
    ) -> list:
        type(self).seen = languages
        return []


class TestSearchAdapter:
    @pytest.mark.parametrize(
        ("provider_id", "expect_country"),
        [("embeddedsubtitles", True), ("my_subs", True), ("subf2m", False)],
    )
    def test_country_variants_only_for_country_aware_plugins(
        self, provider_id: str, expect_country: bool
    ) -> None:
        from subliminal.video import Movie

        provider = build_plugin_provider(provider_id, _SearchHub, ["por", "eng"])()
        provider._impl = _SearchHub()
        provider.list_subtitles(Movie("m.mkv", "M"), {Language("por"), Language("eng")})
        countries = {
            (entry["alpha3"], entry.get("country_alpha2")) for entry in _SearchHub.seen
        }
        assert ("por", None) in countries
        assert (("por", "BR") in countries) is expect_country
        assert ("eng", "US") not in countries

    @pytest.mark.parametrize("tag", ["chi", "zh-TW", "zh-Hant", "zh-HK", "yue"])
    def test_each_chinese_track_in_a_file_answers_a_chinese_request(
        self, tag: str
    ) -> None:
        from subliminal.video import Movie

        from miramedia.subtitles.plugins.vendored.embeddedsubtitles import (
            EmbeddedSubtitlesProvider,
        )

        track = {"index": 2, "codec_name": "subrip", "tags": {"language": tag}}
        provider = build_plugin_provider(
            "embeddedsubtitles", EmbeddedSubtitlesProvider, ["zho"]
        )()
        provider._impl = EmbeddedSubtitlesProvider(
            probe_runner=lambda *_: {"streams": [track]}, path_exists=lambda _: True
        )

        found = provider.list_subtitles(Movie("m.mkv", "M"), {Language("zho")})

        assert len(found) == 1


class TestSubtitleMatches:
    def test_release_info_is_scored_with_guessit(self) -> None:
        from subliminal.video import Movie

        video = Movie(
            "Film.2020.1080p.BluRay.x264-GRP.mkv",
            "Film",
            year=2020,
            source="Blu-ray",
            resolution="1080p",
            release_group="GRP",
        )
        result = {
            "id": "1",
            "release_info": "Other.Thing.720p.HDTV-XX\nFilm.2020.1080p.BluRay.x264-GRP",
            "matches": ["title"],
        }
        subtitle = build_plugin_provider("fakehub", _FakeHub, ["eng"])().subtitle_class(
            Language("eng"), result
        )
        matches = subtitle.get_matches(video)
        assert {"title", "year", "source", "resolution", "release_group"} <= matches
        assert subtitle.info.startswith("Other.Thing.720p.HDTV-XX | Film.2020")
