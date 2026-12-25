"""Adapter-level bounds for vendored subtitle plugins (no live network)."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import threading
import types
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from pathlib import Path
from typing import Any, Self
from unittest.mock import MagicMock
from urllib.response import addinfourl

import pytest
from babelfish import Language
from subliminal.extensions import provider_manager
from subliminal.video import Movie

from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
    ProviderRequestRefusedError,
    ResponseReadLimitError,
    read_bounded_stream,
)
from miramedia.subtitles.plugins import PLUGIN_PROVIDER_IDS, adapter
from miramedia.subtitles.plugins.adapter import (
    _OFFLINE_PLUGINS,
    PluginSubtitle,
    _apply_plugin_http_bounds,
    _bounded_urlopen,
    build_plugin_provider,
)

_RAW_SRT = b"1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\n\r\n"


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return buffer.getvalue()


def _fake_http_plugin(short_name: str) -> object:
    """A plugin instance whose class lives in its own throwaway module.

    Like the vendored plugins, it calls ``urllib.request.urlopen`` through its
    module's ``urllib`` name.
    """
    name = f"miramedia.subtitles.plugins.vendored.{short_name}"
    module = types.ModuleType(name)
    exec(  # noqa: S102 - fixed test source, mirrors a vendored plugin
        "import urllib.request\n"
        "class Plugin:\n"
        "    def _http_get(self, url):\n"
        "        with urllib.request.urlopen(url) as response:\n"
        "            return response.read()\n",
        module.__dict__,
    )
    sys.modules[name] = module
    return module.Plugin()


def _response(read: object) -> MagicMock:
    response = MagicMock()
    response.read = MagicMock(side_effect=read)
    response.__enter__ = MagicMock(return_value=response)
    response.__exit__ = MagicMock(return_value=False)
    return response


class TestVendoredHttpBounds:
    def test_bounded_urlopen_rejects_oversized_stream(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        impl = _fake_http_plugin("fake_plugin_big")
        assert _apply_plugin_http_bounds(impl) == ["urlopen"]
        big = _response(lambda _amt=-1: b"x" * (MAX_SUBTITLE_RESPONSE_BYTES + 1))
        monkeypatch.setattr(adapter, "_open_url", MagicMock(return_value=big))

        with pytest.raises(ResponseReadLimitError):
            impl._http_get("http://example.com/subtitle.zip")

    def test_bounded_urlopen_accepts_small_stream(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        impl = _fake_http_plugin("fake_plugin_small")
        _apply_plugin_http_bounds(impl)
        small = _response([_RAW_SRT, b""])
        monkeypatch.setattr(adapter, "_open_url", MagicMock(return_value=small))

        assert impl._http_get("http://example.com/subtitle.srt") == _RAW_SRT

    def test_bounding_never_touches_the_global_urlopen(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Regression: the old adapter swapped urllib.request.urlopen during each
        # plugin call; concurrent calls could restore a wrapper and leave the
        # subtitle byte cap on every urlopen in the process.
        real = MagicMock(side_effect=lambda *_a, **_k: _response([_RAW_SRT, b""]))
        monkeypatch.setattr(adapter, "_open_url", real)
        original = urllib.request.urlopen
        plugins = [_fake_http_plugin(f"fake_plugin_thread_{i}") for i in range(4)]
        for plugin in plugins:
            _apply_plugin_http_bounds(plugin)
        seen: list[object] = []
        barrier = threading.Barrier(len(plugins))

        def run(plugin: object) -> bytes:
            barrier.wait()
            body = plugin._http_get("http://example.com/x.srt")
            seen.append(urllib.request.urlopen)
            return body

        with ThreadPoolExecutor(max_workers=len(plugins)) as pool:
            bodies = list(pool.map(run, plugins))

        assert bodies == [_RAW_SRT] * len(plugins)
        assert all(fn is original for fn in seen)
        assert urllib.request.urlopen is original

    def test_a_redirect_is_followed_without_its_body(self) -> None:
        opener = urllib.request.build_opener()
        adapter._skip_redirect_bodies(opener)
        opener.open = MagicMock(return_value="next page")
        body = MagicMock()
        read = body.read
        redirect = next(
            h
            for h in opener.handlers
            if isinstance(h, urllib.request.HTTPRedirectHandler)
        )

        for code in (301, 302, 303, 307, 308):
            request = urllib.request.Request("http://a.example/x")
            request.timeout = 5
            answer = getattr(redirect, f"http_error_{code}")(
                request, body, code, "", {"location": "http://a.example/y"}
            )
            assert answer == "next page"

        read.assert_not_called()

    @pytest.mark.parametrize(
        ("url", "target"),
        [
            ("https://10.0.0.5/x", None),
            ("https://93.184.216.34/x", "https://127.0.0.1/admin"),
            ("https://93.184.216.34/x", "http://93.184.216.34/x"),
        ],
    )
    def test_an_internal_or_plain_address_is_refused(
        self, url: str, target: str | None
    ) -> None:
        sent: list[str] = []

        class Network(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
            def https_open(self, req: urllib.request.Request) -> Any:
                sent.append(req.full_url)
                headers = Message()
                headers["Location"] = str(target)
                answer = addinfourl(io.BytesIO(), headers, req.full_url, 302)
                answer.msg = "Found"
                return answer

            http_open = https_open

        opener = urllib.request.build_opener(Network())
        adapter._guard_opener(opener)
        with pytest.raises(ProviderRequestRefusedError):
            opener.open(url)
        assert sent == ([url] if target else [])


class _FakeOpener:
    def __init__(self, response: object) -> None:
        self._response = response

    def add_handler(self, _handler: object) -> None:
        pass

    def open(self, *_args: object, **_kwargs: object) -> object:
        return self._response


class _FakeOpenerPlugin:
    """Shape of subtitlecat/tvsubtitles: reads through ``self._opener``."""

    def __init__(self, response: object) -> None:
        self._opener = _FakeOpener(response)


class _Response:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    def read(self, _amt: int = -1) -> bytes:
        return self._chunks.pop(0) if self._chunks else b""

    read1 = read

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class TestOpenerHttpBounds:
    def test_opener_read_rejects_oversized_body(self) -> None:
        big = b"x" * (MAX_SUBTITLE_RESPONSE_BYTES + 1)
        impl = _FakeOpenerPlugin(_Response([big]))
        # The fake lives in this test module, outside the vendored package.
        assert _apply_plugin_http_bounds(impl) == ["_opener"]

        with (
            impl._opener.open("http://example.com") as response,
            pytest.raises(ResponseReadLimitError),
        ):
            response.read()

    def test_opener_incremental_reads_are_capped_cumulatively(self) -> None:
        chunk = b"x" * (MAX_SUBTITLE_RESPONSE_BYTES // 2 + 1)
        impl = _FakeOpenerPlugin(_Response([chunk, chunk]))
        _apply_plugin_http_bounds(impl)

        with impl._opener.open("http://example.com") as response:
            assert response.read1(65536) == chunk
            with pytest.raises(ResponseReadLimitError):
                response.read1(65536)

    def test_opener_small_body_passes(self) -> None:
        impl = _FakeOpenerPlugin(_Response([_RAW_SRT, b""]))
        _apply_plugin_http_bounds(impl)

        with impl._opener.open("http://example.com") as response:
            assert response.read() == _RAW_SRT

    def test_plugin_without_http_hook_reports_nothing_applied(self) -> None:
        assert _apply_plugin_http_bounds(object()) == []


class TestEveryVendoredPluginIsBounded:
    """Guard against a plugin update silently escaping the HTTP byte cap."""

    @pytest.mark.parametrize("provider_id", PLUGIN_PROVIDER_IDS)
    def test_plugin_http_hooks_are_bounded(self, provider_id: str) -> None:
        provider_cls = provider_manager[provider_id].plugin
        provider = provider_cls()
        provider.initialize()  # raises when a network plugin has no bound hook

        if provider_id in _OFFLINE_PLUGINS:
            return
        impl = provider._impl
        module = sys.modules[type(impl).__module__]
        # The plugin module sees a capped urlopen; the process-wide one is untouched.
        assert module.urllib.request.urlopen is _bounded_urlopen
        assert urllib.request.urlopen is not _bounded_urlopen
        if hasattr(impl, "_opener"):
            assert impl._opener.open._bounded_http

    def test_initialize_fails_closed_without_http_hook(self) -> None:
        provider_cls = build_plugin_provider("fakenet", object, ["eng"])
        with pytest.raises(RuntimeError, match="no HTTP hook"):
            provider_cls().initialize()


class TestReadBoundedStream:
    def test_read_bounded_stream_rejects_overflow(self) -> None:
        stream = MagicMock()
        stream.read = MagicMock(side_effect=lambda _amt: b"x" * 1024)

        with pytest.raises(ResponseReadLimitError):
            read_bounded_stream(stream, max_bytes=512)

    def test_read_bounded_stream_accepts_payload(self) -> None:
        stream = MagicMock()
        stream.read = MagicMock(side_effect=[_RAW_SRT, b""])

        assert (
            read_bounded_stream(stream, max_bytes=MAX_SUBTITLE_MEMBER_BYTES) == _RAW_SRT
        )


class TestEmbeddedSubtitlesMediaPath:
    """A relative library path must not let a file name select an ffmpeg protocol."""

    NAME = "concat:m.mkv"

    def _fetch(self) -> list[PluginSubtitle]:
        provider = provider_manager["embeddedsubtitles"].plugin()
        with provider:
            found = provider.list_subtitles(
                Movie(self.NAME, "M"), {Language.fromalpha2("en")}
            )
            for subtitle in found:
                provider.download_subtitle(subtitle)
        return found

    def test_tools_receive_an_absolute_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        media = Path(self.NAME)
        media.write_bytes(b"video")
        received: dict[str, str] = {}
        stream = {"index": 2, "codec_name": "subrip", "tags": {"language": "eng"}}

        def _run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
            if command[0] == "ffprobe":
                received["ffprobe"] = command[-1]
                stdout = json.dumps({"streams": [stream]}).encode()
            else:
                received["ffmpeg"] = command[command.index("-i") + 1]
                stdout = _RAW_SRT
            return subprocess.CompletedProcess(command, 0, stdout, b"")

        monkeypatch.setattr(subprocess, "run", _run)

        found = self._fetch()

        assert [subtitle.content for subtitle in found] == [
            _RAW_SRT.replace(b"\r\n", b"\n")
        ]
        assert set(received) == {"ffprobe", "ffmpeg"}
        for path in received.values():
            assert Path(path).is_absolute()
            assert Path(path).samefile(media)

    @pytest.mark.skipif(
        shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
        reason="needs ffmpeg and ffprobe",
    )
    def test_real_tools_read_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        Path("in.srt").write_bytes(_RAW_SRT)
        subprocess.run(  # noqa: S603 - argv list, no shell
            [
                *("ffmpeg", "-v", "error", "-i", "in.srt", "-c:s", "srt"),
                *("-metadata:s:s:0", "language=eng", f"file:{self.NAME}"),
            ],
            check=True,
        )

        found = self._fetch()

        assert len(found) == 1
        assert found[0].content is not None
        assert b"Hello" in found[0].content
