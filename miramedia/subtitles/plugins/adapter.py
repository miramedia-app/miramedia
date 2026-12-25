"""Adapter that exposes Provider-Hub catalog plugins as subliminal providers.

The plugins under ``vendored/`` come from the MIT-licensed
``LavX/bazarr-provider-catalog`` and implement a small "Provider Hub v1"
contract — a class with::

    search(video: dict, languages: list[dict], config: dict) -> list[dict]
    download(provider_payload: dict, language: dict, config: dict) -> dict
    select_archive_member(payload, language, members, config) -> dict  # optional

``download`` returns either *content mode* (``content_b64``) or *archive mode*
(``archive_b64`` + ``archive_sha256`` and an optional ``member`` / ``episode`` /
``select_member`` hint): the plugin hands back the raw archive and this host
extracts the member, with the same bounds as every other subtitle download.
Only ZIP is supported here; rar/7z archives are refused with a warning. The
plugin's ``encoding`` is never trusted: subliminal detects it lazily from the
bytes and the language, as it does for its native providers.

They are pure-stdlib and carry zero imports from subliminal or Bazarr, so we
run them in-process (no worker subprocess / no live catalog fetch — that's
Bazarr-Hub infra we don't need) and translate the contract to subliminal's
``Provider`` / ``Subtitle`` interface here.

One generic :class:`PluginProvider` / :class:`PluginSubtitle` pair does the
mapping; :func:`build_plugin_provider` stamps out a concrete provider class
per plugin (subliminal identifies providers by class, registered by name).
"""

from __future__ import annotations

import base64
import binascii
import functools
import hashlib
import io
import logging
import re
import ssl
import sys
import urllib
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, ClassVar, NoReturn, Protocol, Self

from babelfish import Language
from guessit import guessit
from subliminal.matches import guess_matches
from subliminal.providers import Provider
from subliminal.subtitle import Subtitle, fix_line_ending
from subliminal.utils import safely_guessit
from subliminal.video import Episode, Movie, Video

from miramedia.subtitles.bounded_decode import (
    MAX_SUBTITLE_MEMBER_BYTES,
    MAX_SUBTITLE_RESPONSE_BYTES,
    ResponseReadLimitError,
    decode_bounded_zip_with_selector,
    read_bounded_stream,
)
from miramedia.subtitles.builtin_limits import require_public_https

# Package the per-provider loggers hang off. Each provider logs under
# ``miramedia.subtitles.subliminal.plugins.<provider_id>`` — the same
# ``miramedia.subtitles.subliminal.*`` umbrella the built-in subliminal
# providers are rewritten into (see miramedia.logging), so all subtitle
# providers group together. Not derived from ``__name__`` (that would be
# ``miramedia.subtitles.plugins``).
_LOGGER_PACKAGE = "miramedia.subtitles.subliminal.plugins"

# base64 expands 3 bytes to 4; anything longer than this cannot decode to a
# payload inside the byte caps, so it is refused before allocating the decode.
_MAX_ARCHIVE_B64_CHARS = (MAX_SUBTITLE_RESPONSE_BYTES // 3 + 1) * 4
_MAX_CONTENT_B64_CHARS = (MAX_SUBTITLE_MEMBER_BYTES // 3 + 1) * 4

_RAR_MAGIC = b"Rar!"
_SEVEN_ZIP_MAGIC = b"7z\xbc\xaf\x27\x1c"
_SUBTITLE_SUFFIXES = (".srt", ".sub", ".ass", ".ssa", ".vtt")

# Plugins that understand a ``country_alpha2`` on the requested languages (a
# regional variant is a distinct language to them). The app requests plain
# ISO 639-3 languages, so these plugins are also asked for the regional
# variants of the languages below; otherwise e.g. a Brazilian-Portuguese
# track would never match a plain ``por`` request.
_COUNTRY_AWARE_PLUGINS = frozenset({"embeddedsubtitles", "my_subs", "tvsubtitles"})
_COUNTRY_VARIANTS = {"por": ("BR",), "spa": ("MX",), "zho": ("TW", "HK")}
# Plugins that never touch the network (nothing to bound).
_OFFLINE_PLUGINS = frozenset({"embeddedsubtitles"})


class _HTTPReadable(Protocol):
    def read(self, amt: int = -1) -> bytes: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> bool | None: ...


class _BoundedHTTPResponse:
    """Wrap HTTP responses so every read honors the subtitle byte limit.

    ``read()`` buffers the body through :func:`read_bounded_stream`.
    ``read1(n)`` (used by plugins that read incrementally against a deadline)
    is counted cumulatively and raises once the total passes the cap. Other attributes
    (``fp``, ``headers``, ``status``...) are proxied to the real response.
    """

    def __init__(self, response: _HTTPReadable) -> None:
        self._response = response
        self._buffer = b""
        self._total = 0

    def _count(self, chunk: bytes) -> bytes:
        self._total += len(chunk)
        if self._total > MAX_SUBTITLE_RESPONSE_BYTES:
            raise ResponseReadLimitError
        return chunk

    def read(self, amt: int = -1) -> bytes:
        if not self._buffer:
            self._buffer = read_bounded_stream(self._response)
        if amt == -1:
            data, self._buffer = self._buffer, b""
            return data
        chunk = self._buffer[:amt]
        self._buffer = self._buffer[amt:]
        return chunk

    def read1(self, amt: int = -1) -> bytes:
        return self._count(self._response.read1(amt))  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._response, name)

    def __enter__(self) -> Self:
        self._response.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        self._response.__exit__(exc_type, exc_val, exc_tb)


# Only plugin modules in this package get the capped ``urllib`` view.
_VENDORED_PACKAGE = "miramedia.subtitles.plugins.vendored"


class _ModuleView:
    """A module stand-in that overrides some attributes and forwards the rest."""

    def __init__(self, module: ModuleType, **overrides: object) -> None:
        self._module = module
        self.__dict__.update(overrides)

    def __getattr__(self, name: str) -> object:
        return getattr(self._module, name)


class _PublicHttpsOnly(urllib.request.BaseHandler):
    """Check the address of each request, also of a redirect."""

    def http_request(self, request: urllib.request.Request) -> urllib.request.Request:
        require_public_https(request.full_url)
        return request

    https_request = http_request


def _guard_opener(opener: urllib.request.OpenerDirector) -> None:
    opener.add_handler(_PublicHttpsOnly())
    _skip_redirect_bodies(opener)


def _skip_redirect_bodies(opener: urllib.request.OpenerDirector) -> None:
    """Follow redirects without a read of their bodies.

    ``urllib`` reads the full body of a redirect to use the connection again.
    It sends ``Connection: close``, so the body has no use.
    """

    def without_body(follow: Callable[..., object]) -> Callable[..., object]:
        @functools.wraps(follow)
        def wrapped(req: object, fp: Any, *args: object) -> object:  # noqa: ANN401
            fp.read = lambda *_args: b""
            return follow(req, fp, *args)

        return wrapped

    for handler in getattr(opener, "handlers", ()):
        if isinstance(handler, urllib.request.HTTPRedirectHandler):
            for code in (301, 302, 303, 307, 308):
                method = f"http_error_{code}"
                setattr(handler, method, without_body(getattr(handler, method)))


def _open_url(
    url: str | urllib.request.Request,
    data: bytes | None = None,
    timeout: float = 30,
    *,
    context: ssl.SSLContext | None = None,
) -> Any:  # noqa: ANN401 - urllib gives a different type for each scheme
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
    _guard_opener(opener)
    return opener.open(url, data, timeout)


def _bounded_urlopen(*args: Any, **kwargs: Any) -> _BoundedHTTPResponse:  # noqa: ANN401
    return _BoundedHTTPResponse(_open_url(*args, **kwargs))


def _bound_module_urlopen(module: ModuleType) -> bool:
    """Give a plugin module its own ``urllib`` whose ``request.urlopen`` is capped.

    Plugins call ``urllib.request.urlopen`` through their module's ``urllib``
    name. Replacing that name in the plugin module only (once, never undone)
    bounds every plugin read and leaves the process-wide ``urlopen`` alone, so
    concurrent searches and other code cannot see each other's wrapper.
    Returns whether the module uses ``urllib`` (and is now bounded).
    """
    current = getattr(module, "urllib", None)
    if isinstance(current, _ModuleView):
        return True
    if current is not urllib:
        return False
    module.urllib = _ModuleView(  # type: ignore[attr-defined]
        urllib, request=_ModuleView(urllib.request, urlopen=_bounded_urlopen)
    )
    return True


def _bound_opener(impl: object) -> bool:
    """Cap reads from a plugin-owned ``urllib`` opener (``impl._opener``).

    subtitlecat and tvsubtitles build their own opener, so the temporary
    ``urlopen`` patch never sees their traffic.
    """
    opener = getattr(impl, "_opener", None)
    original = getattr(opener, "open", None)
    if original is None:
        return False
    if getattr(original, "_bounded_http", False):
        return True
    _guard_opener(opener)

    @functools.wraps(original)
    def bounded_open(*args: object, **kwargs: object) -> _BoundedHTTPResponse:
        return _BoundedHTTPResponse(original(*args, **kwargs))

    bounded_open._bounded_http = True
    opener.open = bounded_open
    return True


def _apply_plugin_http_bounds(impl: object) -> list[str]:
    """Bound every plugin HTTP read; return the hooks that were applied.

    Plugins fetch either through their module's ``urllib.request.urlopen`` or
    through their own ``_opener``. A plugin with neither yields an empty list,
    which the caller treats as an error (an unbounded read must never be silent).
    """
    applied: list[str] = []
    module = sys.modules.get(type(impl).__module__)
    if (
        module is not None
        and module.__name__.startswith(_VENDORED_PACKAGE + ".")
        and _bound_module_urlopen(module)
    ):
        applied.append("urlopen")
    if _bound_opener(impl):
        applied.append("_opener")
    return applied


def _unsafe_member_name(name: str) -> bool:
    """True for archive member names that could escape a directory.

    Members are never written to disk, but a name like ``../x`` or ``/etc/x``
    signals a hostile archive, so such members are never selected.
    """
    if not name or "\x00" in name:
        return True
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return True
    return ".." in normalized.split("/")


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _episode_target(
    value: object, payload: dict[str, Any]
) -> tuple[int | None, int] | None:
    """Parse the plugin's ``episode`` hint into ``(season | None, episode)``.

    Accepts an int, ``"S01E02"`` / ``"1x02"`` strings and digit strings; a bare
    episode number takes its season from the provider payload when present.
    """
    season = _as_int(payload.get("season"))
    if isinstance(value, str):
        match = re.search(r"[sS](\d+)\s*[eE](\d+)", value) or re.search(
            r"(\d+)\s*[xX]\s*(\d+)", value
        )
        if match:
            return int(match[1]), int(match[2])
    episode = _as_int(value)
    if episode is None:
        return None
    return season, episode


def _int_list(value: object) -> list[int]:
    items = value if isinstance(value, list) else [value]
    return [
        item for item in items if isinstance(item, int) and not isinstance(item, bool)
    ]


def _member_matches_episode(name: str, target: tuple[int | None, int]) -> bool:
    season, episode = target
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    try:
        guess = guessit(base, {"type": "episode"})
    except Exception:  # noqa: BLE001
        return False
    if episode not in _int_list(guess.get("episode")):
        return False
    member_seasons = _int_list(guess.get("season"))
    return season is None or not member_seasons or season in member_seasons


def _member_has_episode(name: str) -> bool:
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    try:
        return bool(_int_list(guessit(base, {"type": "episode"}).get("episode")))
    except Exception:  # noqa: BLE001
        return False


class _ArchiveSelectionError(ValueError):
    """The archive has no member we are willing to extract (reason attached)."""


def _pick_by_episode(
    candidates: list[str], episode_hint: object, payload: dict[str, Any]
) -> str:
    target = _episode_target(episode_hint, payload)
    if target is not None:
        matching = [
            name for name in candidates if _member_matches_episode(name, target)
        ]
        if matching:
            return matching[0]
        if len(candidates) == 1 and not _member_has_episode(candidates[0]):
            return candidates[0]
        msg = f"no archive member matches episode {target}"
        raise _ArchiveSelectionError(msg)
    if len(candidates) == 1:
        return candidates[0]
    msg = "archive has several subtitle members and no episode hint"
    raise _ArchiveSelectionError(msg)


def _zip_selector(
    out: dict[str, Any],
    payload: dict[str, Any],
    language: dict[str, Any],
    plugin_select: Callable[..., object] | None,
    failure: list[str],
) -> Callable[[list[str], object], str]:
    """Build the member selector for an archive-mode download.

    Order: the plugin's ``member`` hint (when present in the archive); then the
    plugin's ``select_archive_member`` when ``select_member`` is set (pin /
    defer / reject); then the ``episode`` hint via guessit; then the single
    subtitle member. Unsafe names are never candidates.
    """

    def select(names: list[str], _payload: object) -> str:
        def reject(reason: str) -> NoReturn:
            failure.append(reason)
            raise _ArchiveSelectionError(reason)

        files = [name for name in names if not name.endswith("/")]
        safe = [name for name in files if not _unsafe_member_name(name)]
        candidates = [
            name for name in safe if name.lower().endswith(_SUBTITLE_SUFFIXES)
        ]

        hint = out.get("member")
        if isinstance(hint, str) and hint:
            if _unsafe_member_name(hint):
                reject("plugin named an unsafe archive member")
            if hint in candidates:
                return hint
        if not candidates:
            reject("archive contains no subtitle member")

        if out.get("select_member") is True:
            if plugin_select is None:
                reject("plugin set select_member but has no select_archive_member")
            try:
                decision = plugin_select(payload, language, safe, {})
            except Exception as exc:  # noqa: BLE001
                reject(f"select_archive_member failed: {exc}")
            verdict = decision.get("decision") if isinstance(decision, dict) else None
            if verdict == "pin":
                pinned = decision.get("member") if isinstance(decision, dict) else None
                if isinstance(pinned, str) and pinned in candidates:
                    return pinned
                reject("select_archive_member pinned a member not in the archive")
            if verdict == "reject":
                reject("select_archive_member rejected the archive")
            if verdict != "defer":
                reject("select_archive_member returned an invalid decision")

        try:
            return _pick_by_episode(candidates, out.get("episode"), payload)
        except _ArchiveSelectionError as exc:
            failure.append(str(exc))
            raise

    return select


def _video_label(video: Video) -> str:
    """Short human label for log lines, matching the other providers' style."""
    if isinstance(video, Episode):
        return f"{video.series} S{(video.season or 0):02d}E{(video.episode or 0):02d}"
    year = f" ({video.year})" if video.year else ""
    return f"{video.title}{year}"


def _language_set(alpha3_codes: list[str]) -> set[Language]:
    """Build the babelfish language set for a plugin from its ISO 639-3 list.

    Codes babelfish can't parse (e.g. region tags like ``pt-BR`` or codes
    outside ISO 639-3) are skipped — the plugin still filters by its own
    language table at search time, this set only gates which requests reach it.
    """
    langs: set[Language] = set()
    for code in alpha3_codes:
        try:
            langs.add(Language(code))
        except Exception:  # noqa: BLE001, S112
            continue
    return langs


def _lang_to_dict(language: Language) -> dict[str, Any]:
    """babelfish Language -> the ``{"alpha2","alpha3",...}`` dict the plugins
    expect in their ``languages`` argument (see each plugin's ``_alpha2_for``)."""
    try:
        alpha2 = language.alpha2
    except Exception:  # noqa: BLE001
        alpha2 = None
    return {
        "alpha3": language.alpha3,
        "alpha2": alpha2,
        "hi": False,
        "forced": False,
    }


def _video_to_dict(video: Video) -> dict[str, Any]:
    """subliminal Video -> the plain dict the plugins read via ``video.get(...)``."""
    common = {
        "year": video.year,
        "release_group": video.release_group,
        "resolution": video.resolution,
        "source": video.source,
        "video_codec": video.video_codec,
        "audio_codec": video.audio_codec,
        "edition": getattr(video, "edition", None),
        "streaming_service": getattr(video, "streaming_service", None),
        # On-disk path (subliminal.scan_video sets ``name`` to the full path).
        # Used by the embeddedsubtitles plugin to read in-file subtitle tracks.
        # Absolute: ffmpeg reads a relative name with a colon as a protocol.
        "path": str(Path(video.name).absolute()),
    }
    if isinstance(video, Episode):
        return {
            **common,
            "kind": "episode",
            "series": video.series,
            "title": video.title,
            "episode_title": video.title,
            "season": video.season,
            "episode": video.episode,
            "imdb_id": video.external_ids.get("imdb_id"),
            "series_imdb_id": video.external_ids.get("series_imdb_id"),
        }
    return {
        **common,
        "kind": "movie",
        "title": video.title,
        "imdb_id": video.external_ids.get("imdb_id"),
    }


class PluginSubtitle(Subtitle):
    """A subtitle backed by a Provider-Hub search result dict."""

    provider_name = "plugin"  # overridden per concrete subclass

    def __init__(self, language: Language, result: dict[str, Any]) -> None:
        super().__init__(
            language,
            str(result.get("id", "")),
            hearing_impaired=bool((result.get("language") or {}).get("hi")),
            page_link=result.get("page_link"),
        )
        self.result = result
        # The plugin already computed subliminal-shaped match tokens; unknown
        # tokens are ignored by the scorer (scores.get(match, 0)).
        self._matches = {str(m) for m in (result.get("matches") or [])}

    def get_matches(self, video: Video) -> set[str]:
        """Plugin match tokens plus release-name matches scored by subliminal.

        ``release_info`` is a clean release name (one per line when a result
        lists several), so like native providers we run guessit over it and
        score the guess against the video. Lines are not merged: tokens from
        different releases would overclaim, so only the best line counts.
        """
        matches = set(self._matches)
        kind = "episode" if isinstance(video, Episode) else "movie"
        best: set[str] = set()
        for line in self._release_names():
            try:
                found = guess_matches(video, safely_guessit(line, {"type": kind}))
            except Exception:  # noqa: BLE001, S112
                continue
            if len(found) > len(best):
                best = found
        return matches | best

    def _release_names(self) -> list[str]:
        raw = str(self.result.get("release_info") or "")
        return [line.strip() for line in raw.splitlines() if line.strip()]

    @property
    def info(self) -> str:
        names = self._release_names()
        return " | ".join(names) if names else str(self.result.get("id") or "")


class PluginProvider(Provider):
    """Generic subliminal provider that delegates to a Hub-v1 plugin class."""

    # Set by build_plugin_provider on each concrete subclass.
    hub_class: ClassVar[type | None] = None
    provider_id: ClassVar[str] = ""
    languages: ClassVar[set[Language]] = set()
    video_types: ClassVar[tuple[type[Video], ...]] = (Episode, Movie)
    subtitle_class: ClassVar[type[PluginSubtitle]] = PluginSubtitle

    def __init__(self) -> None:
        self._impl: Any = None

    @property
    def _log(self) -> logging.Logger:
        return logging.getLogger(f"{_LOGGER_PACKAGE}.{self.provider_id}")

    def initialize(self) -> None:
        impl = self.hub_class()  # type: ignore[misc]
        if self.provider_id not in _OFFLINE_PLUGINS and not _apply_plugin_http_bounds(
            impl
        ):
            # Fail closed: a plugin whose HTTP reads we cannot bound must not run.
            msg = f"plugin {self.provider_id} exposes no HTTP hook to bound"
            raise RuntimeError(msg)
        self._impl = impl

    def terminate(self) -> None:
        self._impl = None

    def list_subtitles(
        self, video: Video, languages: set[Language]
    ) -> list[PluginSubtitle]:
        lang_dicts = [_lang_to_dict(lang) for lang in languages]
        if self.provider_id in _COUNTRY_AWARE_PLUGINS:
            lang_dicts += [
                {**entry, "country_alpha2": country}
                for entry in lang_dicts
                for country in _COUNTRY_VARIANTS.get(entry["alpha3"], ())
            ]
        video_dict = _video_to_dict(video)
        try:
            results = self._impl.search(video_dict, lang_dicts, {}) or []
        except Exception:  # noqa: BLE001
            self._log.warning("Search failed", exc_info=True)
            return []

        subtitles: list[PluginSubtitle] = []
        for result in results:
            alpha3 = ((result.get("language") or {}).get("alpha3")) or ""
            try:
                language = Language(alpha3)
            except Exception:  # noqa: BLE001, S112
                continue
            if language not in languages:
                continue
            subtitles.append(self.subtitle_class(language, result))
        self._log.info("Found %d subtitles for %s", len(subtitles), _video_label(video))
        return subtitles

    def download_subtitle(self, subtitle: PluginSubtitle) -> None:
        payload = subtitle.result.get("provider_payload") or {}
        language = dict(
            subtitle.result.get("language") or _lang_to_dict(subtitle.language)
        )
        language.setdefault("alpha3", subtitle.language.alpha3)
        try:
            out = self._impl.download(payload, language, {})
        except Exception:  # noqa: BLE001
            self._log.warning("Download failed", exc_info=True)
            return
        if isinstance(out, bytes | bytearray):
            out = {"content_b64": base64.b64encode(bytes(out)).decode("ascii")}
        if not isinstance(out, dict):
            return
        if "archive_b64" in out:
            content = self._extract_archive(out, payload, language)
        elif out.get("empty") or not out.get("content_b64"):
            return
        else:
            content = self._decode_content(out["content_b64"])
        if content is None:
            return
        # Encoding is left to subliminal (lazy detection from bytes + language),
        # exactly as for native providers; the plugin's ``encoding`` is ignored.
        subtitle.content = fix_line_ending(content)

    def _decode_content(self, content_b64: object) -> bytes | None:
        if (
            not isinstance(content_b64, str)
            or len(content_b64) > _MAX_CONTENT_B64_CHARS
        ):
            self._log.warning("Returned oversized or malformed subtitle content")
            return None
        try:
            content = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            self._log.warning("Returned undecodable content", exc_info=True)
            return None
        if len(content) > MAX_SUBTITLE_MEMBER_BYTES:
            self._log.warning("Returned oversized subtitle content")
            return None
        return content

    def _extract_archive(
        self, out: dict[str, Any], payload: dict[str, Any], language: dict[str, Any]
    ) -> bytes | None:
        """Verify and extract one subtitle member from an archive-mode download."""
        archive_b64 = out.get("archive_b64")
        if (
            not isinstance(archive_b64, str)
            or len(archive_b64) > _MAX_ARCHIVE_B64_CHARS
        ):
            self._log.warning("Returned oversized or malformed archive")
            return None
        try:
            archive = base64.b64decode(archive_b64, validate=True)
        except (binascii.Error, ValueError):
            self._log.warning("Returned undecodable archive", exc_info=True)
            return None
        if not archive or len(archive) > MAX_SUBTITLE_RESPONSE_BYTES:
            self._log.warning("Returned empty or oversized archive")
            return None
        expected = out.get("archive_sha256")
        if (
            not isinstance(expected, str)
            or hashlib.sha256(archive).hexdigest() != expected.strip().lower()
        ):
            self._log.warning("Archive sha256 missing or mismatched; discarding")
            return None
        if archive.startswith((_RAR_MAGIC, _SEVEN_ZIP_MAGIC)):
            kind = "rar" if archive.startswith(_RAR_MAGIC) else "7z"
            self._log.warning(
                "Provider returned a %s archive; only zip is supported, skipping", kind
            )
            return None
        if not zipfile.is_zipfile(io.BytesIO(archive)):
            self._log.warning("Provider returned an unrecognized archive format")
            return None

        failure: list[str] = []
        selector = _zip_selector(
            out,
            payload,
            language,
            getattr(self._impl, "select_archive_member", None),
            failure,
        )
        decoded = decode_bounded_zip_with_selector(archive, selector, payload)
        if decoded.content is None:
            self._log.warning(
                "No subtitle extracted from archive (%s)",
                failure[0] if failure else decoded.zip_failure or "rejected",
            )
            return None
        return decoded.content


def build_plugin_provider(
    provider_id: str,
    hub_class: type,
    alpha3_codes: list[str],
    video_types: tuple[type[Video], ...] = (Episode, Movie),
) -> type[PluginProvider]:
    """Create a concrete subliminal provider class for one Hub plugin."""
    subtitle_cls = type(
        f"{provider_id.title().replace('_', '')}PluginSubtitle",
        (PluginSubtitle,),
        {"provider_name": provider_id},
    )
    return type(
        f"{provider_id.title().replace('_', '')}PluginProvider",
        (PluginProvider,),
        {
            "provider_id": provider_id,
            "hub_class": hub_class,
            "languages": _language_set(alpha3_codes),
            "video_types": video_types,
            "subtitle_class": subtitle_cls,
        },
    )
