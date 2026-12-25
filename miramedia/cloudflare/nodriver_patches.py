"""Changes to nodriver at run time, for a slow computer. Each one applies one time."""

from __future__ import annotations

import asyncio
import logging

from miramedia.cloudflare import chromium

log = logging.getLogger(__name__)

_patched = False


# websockets defaults the CDP opening-handshake to 10s. On a resource-tight
# NAS, chromium's NetworkService crashes + auto-restarts once on cold start
# ("Network service crashed or was terminated, restarting service") and the
# browser main thread is busy through that window, so a 10s handshake races
# it and fails ("timed out during opening handshake") even though DevTools
# is up and chromium recovers. Give the handshake enough room to outlast the
# restart instead of killing + relaunching the whole browser.
_WS_OPEN_TIMEOUT_SECONDS = 45.0


def patch_nodriver_http_api() -> None:
    """Replace nodriver's HTTPApi opener with one that ignores system /
    env proxies. urllib.request.urlopen by default honors HTTP_PROXY,
    ``/etc/environment`` proxies, and (on macOS) the system network
    prefs — which routes 127.0.0.1 probes through a proxy that doesn't
    exist, surfacing as a generic timeout. Force a direct opener.
    """
    import urllib.request

    from nodriver.core.browser import HTTPApi

    async def patched_request(
        self,  # noqa: ANN001 — patched HTTPApi method, dynamic nodriver types
        endpoint,  # noqa: ANN001
        method: str = "get",
        data=None,  # noqa: ANN001
    ) -> object:
        import json as _json
        import urllib.parse as _up

        url = _up.urljoin(self.api, f"json/{endpoint}" if endpoint else "/json")
        if data and method.lower() == "get":
            msg = "get requests cannot contain data"
            raise ValueError(msg)
        # URL is always nodriver's local DevTools endpoint (127.0.0.1
        # http) built from ``self.api`` — not user input, no file:/custom
        # scheme reachable. S310 is a false positive here.
        req = urllib.request.Request(url)  # noqa: S310
        req.method = method
        req.data = _json.dumps(data).encode("utf-8") if data else None
        # Bypass any system / env proxy — DevTools is local-only.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        response = await asyncio.get_running_loop().run_in_executor(
            None, lambda: opener.open(req, timeout=10)
        )
        return _json.loads(response.read())

    HTTPApi._request = patched_request


def patch_nodriver_ws_open_timeout() -> None:
    """Inject a larger ``open_timeout`` into nodriver's CDP websocket
    connect. nodriver calls ``websockets.connect(url, ping_timeout=...,
    max_size=...)`` with no ``open_timeout``, so the opening handshake uses
    the websockets default (10s). That's too tight on a NAS where chromium's
    NetworkService crashes + restarts once on cold start — see
    ``_WS_OPEN_TIMEOUT_SECONDS``. Wrapping ``connect`` to default the
    ``open_timeout`` lets the handshake outlast the restart window.
    """
    from nodriver.core import connection as _conn

    original_connect = _conn.websockets.connect

    def patched_connect(*args, **kwargs) -> object:  # noqa: ANN002, ANN003 — passthrough to websockets.connect
        kwargs.setdefault("open_timeout", _WS_OPEN_TIMEOUT_SECONDS)
        return original_connect(*args, **kwargs)

    _conn.websockets.connect = patched_connect


def patch_nodriver_connect_retries(launch_timeout_seconds: float | None = None) -> None:
    """Wrap ``Browser.start`` to:

    - extend the version-probe budget beyond nodriver's hardcoded 2.5s
      (containers + slow NAS can take 30-60s+ to expose DevTools);
    - tail chromium stderr live, breaking out the moment we see the
      ``DevTools listening on ws://...`` confirmation line — that's the
      authoritative "DevTools is ready" signal, no more polling
      guesswork;
    - bypass any HTTP proxy when probing ``http://127.0.0.1:<port>/json/version``
      (urllib honors ``http_proxy`` / system proxies for all hosts unless
      ``NO_PROXY`` is set — defensive: nodriver's HTTPApi uses urllib).

    Only the first call changes nodriver."""
    global _patched
    if _patched:
        return
    from nodriver import ContraDict
    from nodriver.core.browser import Browser as _NDBrowser

    original_start = _NDBrowser.start

    # Upstream nodriver waits only 2.5s for DevTools; Synology-class
    # hardware can take 60-90s to expose it on cold start under load.
    # ``launch_timeout_seconds`` comes from CloudflareConfig.browser_launch_
    # timeout_seconds. The patch is applied + cached once per process, so
    # the first launch's value is authoritative process-wide.
    probe_interval = 0.5
    budget_seconds = max(probe_interval, float(launch_timeout_seconds or 120.0))

    patch_nodriver_http_api()
    patch_nodriver_ws_open_timeout()

    async def patched_start(self_) -> object:  # noqa: ANN001 — nodriver Browser imported lazily, no static type available
        # Kick off the live stderr tail BEFORE original_start runs the
        # nodriver-internal probe loop. Tail sets ``devtools_ready`` on
        # the "DevTools listening" line, and ``fatal_event`` on known-
        # unrecoverable conditions (network service crash → DevTools
        # HTTP responder wedges).
        devtools_ready = asyncio.Event()
        fatal_event = asyncio.Event()
        stderr_lines: list[str] = []
        tail_task: asyncio.Task | None = None

        def _start_tail() -> None:
            nonlocal tail_task
            proc = getattr(self_, "_process", None)
            if proc is None or proc.stderr is None:
                return
            if tail_task is not None:
                return
            tail_task = asyncio.create_task(
                chromium.tail_chromium_stderr(
                    proc.stderr, devtools_ready, stderr_lines, fatal_event
                )
            )

        try:
            try:
                await original_start(self_)
            except Exception:
                log.debug(
                    "chromium original_start failed; falling back to manual probe",
                    exc_info=True,
                )
            else:
                _start_tail()
                return self_
            _start_tail()
            end_time = asyncio.get_event_loop().time() + budget_seconds
            while asyncio.get_event_loop().time() < end_time:
                if fatal_event.is_set():
                    log.warning(
                        "chromium emitted a fatal-state line (network service "
                        "crashed / GPU launch failure); aborting probe early"
                    )
                    break
                if devtools_ready.is_set():
                    try:
                        info = await self_._http.get("version")
                        self_.info = ContraDict(info, silent=True)
                        if self_.info:
                            break
                    except Exception as exc:  # noqa: BLE001
                        # Expected during cold start (DevTools port not open
                        # yet) — terse, no traceback. A NAS that takes 100+
                        # retries would otherwise dump 100+ stack traces.
                        # The genuine-failure path below logs chromium stderr
                        # if the probe never converges.
                        log.debug("DevTools version probe failed; retrying (%s)", exc)
                else:
                    # Tail hasn't seen the marker — try a regular probe
                    # in case stderr buffering ate the line.
                    try:
                        info = await self_._http.get("version")
                        self_.info = ContraDict(info, silent=True)
                        if self_.info:
                            break
                    except Exception as exc:  # noqa: BLE001
                        # Expected during cold start (DevTools port not open
                        # yet) — terse, no traceback. A NAS that takes 100+
                        # retries would otherwise dump 100+ stack traces.
                        # The genuine-failure path below logs chromium stderr
                        # if the probe never converges.
                        log.debug("DevTools version probe failed; retrying (%s)", exc)
                try:
                    await asyncio.wait_for(
                        devtools_ready.wait(), timeout=probe_interval
                    )
                except TimeoutError:
                    pass
            if not getattr(self_, "info", None):
                chromium.log_stderr_lines(stderr_lines)
                await chromium.dump_chromium_stderr(self_)
                reason = (
                    "network service crashed early"
                    if fatal_event.is_set()
                    else f"{budget_seconds:.0f}s wait exhausted"
                )
                msg = f"miramedia: chromium DevTools never came up ({reason})"
                raise Exception(msg)  # noqa: TRY002, TRY301 — generic launch failure, re-raised verbatim to existing broad callers
            self_.websocket_url = self_.info.webSocketDebuggerUrl
            await self_.attach()
            return self_  # noqa: TRY300 — must stay in try; preceding attach() is guarded by the except below
        except BaseException:
            # Includes asyncio.CancelledError. Surface whatever chromium
            # printed before we bail — without this the only thing
            # downstream sees is "launch cancelled" with no context.
            if stderr_lines:
                chromium.log_stderr_lines(stderr_lines)
            raise
        finally:
            if tail_task is not None and not tail_task.done():
                tail_task.cancel()

    _NDBrowser.start = patched_start
    _patched = True
    log.debug(
        "Patched nodriver Browser.start with %.0fs probe window + live stderr tail",
        budget_seconds,
    )
