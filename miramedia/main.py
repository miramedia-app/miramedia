import logging
import mimetypes
import os
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import uvicorn
from asgi_correlation_id import CorrelationIdMiddleware
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator
from starlette.datastructures import Headers
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from starlette.routing import Match, Mount
from starlette.staticfiles import NotModifiedResponse
from starlette.types import Scope

import miramedia.imports.router as imports_router
import miramedia.movies.router as movies_router
import miramedia.shows.router as shows_router
import miramedia.torrents.router as torrents_router
from miramedia.auth.account_routes import (
    get_auth_router,
    get_register_router,
    get_reset_password_router,
    get_setup_router,
    get_users_router,
    get_verify_router,
)
from miramedia.auth.login_security import router as login_security_router
from miramedia.auth.router import (
    auth_metadata_router,
    get_openid_router,
)
from miramedia.auth.router import (
    users_router as custom_users_router,
)
from miramedia.auth.runtime import (
    OAuthRuntimeMiddleware,
    password_accounts_enabled,
    password_login_enabled,
)
from miramedia.auth.token_scopes import (
    SCOPE_OPS_READ,
    TOKEN_SCOPE_PUBLIC,
    BindRequestMiddleware,
    token_scope,
)
from miramedia.auth.users import (
    bearer_auth_backend,
    cookie_auth_backend,
    current_active_user,
    require_metrics_access,
)
from miramedia.config import MiraMediaConfig
from miramedia.core.live_middleware import (
    LiveCORSMiddleware,
    LiveProxyHeadersMiddleware,
)
from miramedia.core.security_headers import (
    SecurityHeadersMiddleware,
    apply_security_headers,
    page_headers,
)
from miramedia.exceptions import register_exception_handlers
from miramedia.filesystem_checks import run_filesystem_checks
from miramedia.logging import LOGGING_CONFIG, setup_logging
from miramedia.notifications.router import router as notification_router
from miramedia.rate_limit import (
    SlidingWindowLimiter,
    configured_workers,
    effective_budget,
)
from miramedia.version import APP_VERSION

setup_logging()

config = MiraMediaConfig()
log = logging.getLogger(__name__)

if config.misc.development:
    log.warning("Development Mode activated!")

run_filesystem_checks(config, log)

BASE_PATH = os.getenv("BASE_PATH", "")
FRONTEND_FILES_DIR = os.getenv("FRONTEND_FILES_DIR")
DISABLE_FRONTEND_MOUNT = (
    os.getenv("MIRAMEDIA_DISABLE_FRONTEND_MOUNT", "").lower() == "true"
)
FRONTEND_FOLLOW_SYMLINKS = os.getenv("FRONTEND_FOLLOW_SYMLINKS", "").lower() == "true"

log.info("Hello World!")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator:
    from miramedia.startup import (
        SchedulerContext,
        configure_threadpool,
        is_scheduler_disabled,
        keep_leading,
        lead_embedded_scheduler,
        schedule_import_queue_warmup,
        shutdown_startup,
        start_library_watcher,
        start_native_torrent_client,
        start_notification_delivery_health,
        start_persistence,
        warm_cloudflare_bypass,
    )

    scheduler_ctx = SchedulerContext()
    try:
        configure_threadpool()
        await start_notification_delivery_health()
        await start_persistence()
        start_library_watcher()
        schedule_import_queue_warmup()
        await start_native_torrent_client()
        warm_cloudflare_bypass()

        if is_scheduler_disabled():
            log.info(
                "MIRAMEDIA_SCHEDULER_DISABLED=true — task runtime and "
                "encode workers skipped on this worker"
            )
            yield
        else:
            lost = await lead_embedded_scheduler(scheduler_ctx)
            if lost is None:
                log.info(
                    "Another process owns the scheduler lock; this worker serves "
                    "the API and takes over the scheduler when the lock is free"
                )
            keep_leading(scheduler_ctx, lost)
            yield
    finally:
        await shutdown_startup(scheduler_ctx)


# Swagger UI / ReDoc are replaced by the embedded Scalar API reference in the
# docs site (frontend /docs/api-reference). The backend only exposes the raw
# OpenAPI schema at /openapi.json.
app = FastAPI(
    root_path=BASE_PATH,
    lifespan=lifespan,
    title="MiraMedia",
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
    # The route below needs a login.
    openapi_url=None,
    # No OTLP exporters from ambient OTEL_* env vars; export stays opt-in.
    telemetry={"auto_configure": False},
)
app.add_middleware(OAuthRuntimeMiddleware)


@app.get(
    "/openapi.json",
    include_in_schema=False,
    dependencies=[Depends(current_active_user)],
)
@token_scope(TOKEN_SCOPE_PUBLIC)  # each token may read the schema
def openapi_schema(request: Request) -> JSONResponse:
    schema = app.openapi()
    root_path = request.scope.get("root_path", "").rstrip("/")
    if root_path:
        schema = {**schema, "servers": [{"url": root_path}]}
    return JSONResponse(schema)


@app.middleware("http")
async def server_timing_middleware(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    response.headers["Server-Timing"] = f"app;dur={duration_ms:.1f}"
    return response


def _path_without_prefix(request: Request) -> str:
    """The request path as the routes see it, without the prefix from BASE_PATH."""
    path = request.url.path
    prefix = request.scope.get("root_path", "").rstrip("/")
    if prefix and (path == prefix or path.startswith(f"{prefix}/")):
        return path[len(prefix) :] or "/"
    return path


@app.middleware("http")
async def api_trailing_slash_redirect_middleware(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Make the trailing-slash variant of API collection-root endpoints resolve.

    Collection roots are declared ``@router.get("")`` so the canonical path is
    the *no-slash* form (e.g. ``GET /api/v1/shows``); the OpenAPI spec and the
    generated frontend client both use that form. Starlette ships
    ``redirect_slashes=True`` which would normally 307 ``/api/v1/shows/`` →
    ``/api/v1/shows``, but that fallback only runs when *no* route matches the
    incoming path. The SPA is served from a catch-all ``app.mount("/")``: a
    ``Mount`` at ``/`` returns ``Match.FULL`` for *every* path, so the
    trailing-slash request is handed straight to ``StaticFiles`` (which 404s on
    the missing file) before Starlette ever reaches its slash-redirect logic.

    Rather than touch dozens of route decorators (which would change the OpenAPI
    paths / the generated API client), we restore the missing behaviour in one
    place: for any ``/api/`` path ending in ``/``, strip the slash and, *only if*
    the stripped path matches a real registered route, emit a 307 to the
    canonical no-slash form. Paths that don't map to a route (genuine 404s,
    unknown API paths) fall through untouched, so existing 404 behaviour and the
    SPA fallback are unaffected.
    """
    path = _path_without_prefix(request)
    if (
        path.startswith("/api/")
        and path.endswith("/")
        and path != "/api/"
        and path != "/api//"
    ):
        stripped = path.rstrip("/")
        # Probe the registered routes against the stripped path using a shallow
        # scope copy. Only redirect when something actually handles the no-slash
        # form, so genuine unknown paths keep 404ing.
        probe_scope = dict(request.scope)
        probe_scope["path"] = stripped
        for route in app.router.routes:
            match, _ = route.matches(probe_scope)
            # A bare ``Mount("/")`` matches everything; skip it so we only react
            # to real API routes, not the SPA catch-all.
            if match != Match.NONE and not (
                isinstance(route, Mount) and route.path == ""
            ):
                target = request.scope.get("root_path", "").rstrip("/") + stripped
                if request.url.query:
                    target = f"{target}?{request.url.query}"
                return RedirectResponse(url=target, status_code=307)
    return await call_next(request)


# Middleware order: Starlette's add_middleware() inserts at position 0 and
# build_middleware_stack() wraps in reverse, so the LAST add_middleware call
# is the OUTERMOST layer. Registration order below therefore yields, outermost
# → innermost:
#   Prometheus metrics (when on) → SecurityHeaders → BindRequest → CorrelationId →
#   GZip → LiveCORS → LiveProxyHeaders → the @app.middleware functions above → app.
# SecurityHeaders must stay outside the layers that answer themselves (CORS
# preflight, gzip'd errors), because it stamps headers on their responses. Starlette
# answers unhandled errors outside this stack; unhandled_error_handler covers them.
app.add_middleware(LiveProxyHeadersMiddleware)
log.info("CORS URLs activated for following origins: %s", config.misc.cors_urls)
app.add_middleware(
    LiveCORSMiddleware,
    allow_credentials=True,
    allow_methods=["GET", "PUT", "POST", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    # Without these, cross-origin JS cannot read the total or the next page of a list.
    expose_headers=["X-Total-Count", "X-Next-Cursor"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(CorrelationIdMiddleware, header_name="X-Correlation-ID")
app.add_middleware(BindRequestMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
api_app = APIRouter(prefix="/api/v1")

from miramedia.core.router import router as core_router  # noqa: E402

api_app.include_router(core_router)

_LOGIN_BUDGET = effective_budget(10)
_RESET_PASSWORD_BUDGET = effective_budget(5)
_REGISTER_BUDGET = effective_budget(5)
_VERIFY_BUDGET = effective_budget(5)

_login_limiter = SlidingWindowLimiter(max_requests=_LOGIN_BUDGET, window_seconds=60.0)
_openid_limiter = SlidingWindowLimiter(
    max_requests=effective_budget(60), window_seconds=60.0
)
_reset_password_limiter = SlidingWindowLimiter(
    max_requests=_RESET_PASSWORD_BUDGET, window_seconds=300.0
)
_register_limiter = SlidingWindowLimiter(
    max_requests=_REGISTER_BUDGET, window_seconds=3600.0
)
_verify_limiter = SlidingWindowLimiter(
    max_requests=_VERIFY_BUDGET, window_seconds=900.0
)

_workers_for_limits = configured_workers()
if _workers_for_limits > 1:
    log.info(
        "Auth rate limits divided across %d workers: "
        "login %d/60s, reset %d/300s, register %d/3600s, verify %d/900s",
        _workers_for_limits,
        _LOGIN_BUDGET,
        _RESET_PASSWORD_BUDGET,
        _REGISTER_BUDGET,
        _VERIFY_BUDGET,
    )


def _normalize_identifier(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return normalized or None


def _password_login_enabled(request: Request) -> None:
    # Logout shares the router; OIDC users must still be able to log out.
    if request.url.path.endswith("/logout"):
        return
    if not password_login_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password login is disabled; sign in with OpenID Connect",
        )


def _password_accounts_enabled() -> None:
    if not password_accounts_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password login is disabled; sign in with OpenID Connect",
        )


def _registration_enabled() -> None:
    if not MiraMediaConfig().auth.allow_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is disabled",
        )


async def _limit_login(request: Request) -> None:
    # The auth routers also expose /logout; only throttle login attempts.
    if not request.url.path.endswith("/login"):
        return
    client_host = request.client.host if request.client else "unknown"
    _login_limiter.check(f"{client_host}:login")

    try:
        form = await request.form()
        identifier = _normalize_identifier(form.get("username"))
    except Exception:  # noqa: BLE001
        identifier = None
    if identifier is not None:
        _login_limiter.check(f"acct:{identifier}:login")


async def _limit_openid(request: Request) -> None:
    # Each call does cryptographic work, and a callback also calls the provider.
    client_host = request.client.host if request.client else "unknown"
    _openid_limiter.check(client_host)


async def _limit_own_account_update(request: Request) -> None:
    # The route checks the current password and tells if an address is taken.
    if request.method == "PATCH" and request.url.path.endswith("/users/me"):
        client_host = request.client.host if request.client else "unknown"
        _login_limiter.check(f"{client_host}:account")


async def _guard_setup(request: Request) -> None:
    # The status route shares the router and stays open.
    if request.method != "POST":
        return
    client_host = request.client.host if request.client else "unknown"
    _login_limiter.check(f"{client_host}:setup")
    _password_accounts_enabled()


async def _limit_password_reset(request: Request) -> None:
    client_host = request.client.host if request.client else "unknown"
    path = request.url.path
    _reset_password_limiter.check(f"{client_host}:{path}")

    try:
        body = await request.json()
        email = (
            _normalize_identifier(body.get("email")) if isinstance(body, dict) else None
        )
    except Exception:  # noqa: BLE001
        email = None
    if email is not None:
        _reset_password_limiter.check(f"acct:{email}:{path}")


async def _limit_register(request: Request) -> None:
    if not request.url.path.endswith("/register"):
        return
    client_host = request.client.host if request.client else "unknown"
    path = request.url.path
    _register_limiter.check(f"{client_host}:{path}")

    try:
        body = await request.json()
        email = (
            _normalize_identifier(body.get("email")) if isinstance(body, dict) else None
        )
    except Exception:  # noqa: BLE001
        email = None
    if email is not None:
        _register_limiter.check(f"acct:{email}:{path}")


async def _limit_verify(request: Request) -> None:
    path = request.url.path
    if not path.endswith(("/request-verify-token", "/verify")):
        return
    client_host = request.client.host if request.client else "unknown"
    _verify_limiter.check(f"{client_host}:{path}")

    if path.endswith("/request-verify-token"):
        try:
            body = await request.json()
            email = (
                _normalize_identifier(body.get("email"))
                if isinstance(body, dict)
                else None
            )
        except Exception:  # noqa: BLE001
            email = None
        if email is not None:
            _verify_limiter.check(f"acct:{email}:{path}")


api_app.include_router(
    get_auth_router(bearer_auth_backend),
    prefix="/auth/jwt",
    tags=["auth"],
    dependencies=[Depends(_limit_login), Depends(_password_login_enabled)],
)
api_app.include_router(
    get_auth_router(cookie_auth_backend),
    prefix="/auth/cookie",
    tags=["auth"],
    dependencies=[Depends(_limit_login), Depends(_password_login_enabled)],
)
api_app.include_router(
    get_setup_router(),
    prefix="/auth",
    tags=["auth"],
    dependencies=[Depends(_guard_setup)],
)
api_app.include_router(
    get_register_router(),
    prefix="/auth",
    tags=["auth"],
    dependencies=[
        Depends(_password_accounts_enabled),
        Depends(_registration_enabled),
        Depends(_limit_register),
    ],
)
api_app.include_router(
    get_reset_password_router(),
    prefix="/auth",
    tags=["auth"],
    dependencies=[Depends(_password_accounts_enabled), Depends(_limit_password_reset)],
)
api_app.include_router(
    get_verify_router(),
    prefix="/auth",
    tags=["auth"],
    dependencies=[Depends(_limit_verify)],
)
api_app.include_router(custom_users_router)
api_app.include_router(login_security_router)
api_app.include_router(
    get_users_router(),
    prefix="/users",
    tags=["users"],
    dependencies=[Depends(_limit_own_account_update)],
)
api_app.include_router(auth_metadata_router)
api_app.include_router(
    get_openid_router(),
    tags=["openid"],
    prefix="/auth/oauth",
    dependencies=[Depends(_limit_openid)],
)

api_app.include_router(shows_router.router)
api_app.include_router(shows_router.episodes_router)
api_app.include_router(shows_router.seasons_router)
api_app.include_router(torrents_router.router)
api_app.include_router(torrents_router.webhook_router)
api_app.include_router(movies_router.router)
api_app.include_router(imports_router.router)
api_app.include_router(notification_router)

# SSE event stream — server-push channel that replaces dashboard polling
# loops on /dashboard/torrents and /dashboard/imports. Clients receive
# small ``{id}`` notifications and re-fetch via the REST endpoints they
# already use, so this stays additive to the existing API surface.
# The router imports below are deferred to avoid circular import / startup
# ordering issues — hence the E402 suppressions on each.
from miramedia.events.router import router as events_router  # noqa: E402

api_app.include_router(events_router)

from miramedia.indexers.router import router as indexers_router  # noqa: E402
from miramedia.logs.router import router as logs_router  # noqa: E402
from miramedia.prune.router import router as prune_router  # noqa: E402
from miramedia.settings.router import router as settings_router  # noqa: E402
from miramedia.updates.router import router as updates_router  # noqa: E402
from miramedia.viewing_sync.router import (  # noqa: E402
    router as viewing_sync_router,
)
from miramedia.viewing_sync.router import (  # noqa: E402
    webhook_router as viewing_sync_webhook_router,
)
from miramedia.viewing_sync.trakt.router import (  # noqa: E402
    router as trakt_router,
)

api_app.include_router(indexers_router)
api_app.include_router(logs_router)
api_app.include_router(settings_router)
api_app.include_router(prune_router)
api_app.include_router(viewing_sync_router)
api_app.include_router(viewing_sync_webhook_router)
api_app.include_router(trakt_router)
api_app.include_router(updates_router)

from miramedia.playback.router import router as playback_router  # noqa: E402
from miramedia.saved_views.router import router as saved_views_router  # noqa: E402
from miramedia.streams.router import router as streams_router  # noqa: E402
from miramedia.subtitles.router import router as subtitles_router  # noqa: E402
from miramedia.upcoming.router import router as calendar_router  # noqa: E402
from miramedia.watchlists.router import router as watchlists_router  # noqa: E402

api_app.include_router(playback_router)
api_app.include_router(watchlists_router)
api_app.include_router(calendar_router)
api_app.include_router(saved_views_router)
api_app.include_router(streams_router)
api_app.include_router(subtitles_router)

# Mount requests router unconditionally so types appear in the OpenAPI
# spec; the router itself enforces the runtime ``requests.enabled`` flag
# via ``require_requests_enabled``. (import deferred: circular-import / ordering)
from miramedia.requests.router import router as requests_router  # noqa: E402

api_app.include_router(requests_router)
if config.requests.enabled:
    log.info("Requests feature enabled")

# Web Vitals beacon endpoint (POST /api/v1/analytics/vitals). Hidden from
# the OpenAPI schema by the router itself — it's an operational sink for
# the frontend, not a public API. The full Prometheus surface is exposed
# at /api/v1/metrics below. (import deferred: circular-import / ordering)
from miramedia.observability.router import router as observability_router  # noqa: E402

api_app.include_router(observability_router)
from miramedia.diagnostics.router import router as diagnostics_router  # noqa: E402
from miramedia.encode.router import router as encode_router  # noqa: E402
from miramedia.feeds.router import router as feeds_router  # noqa: E402
from miramedia.ops.router import router as ops_router  # noqa: E402

api_app.include_router(ops_router)
api_app.include_router(diagnostics_router)
api_app.include_router(encode_router)
api_app.include_router(feeds_router)

# Sonarr/Radarr compatibility shim for Bazarr — always mounted (like requests);
# auth returns 401 until subtitles.bazarr.shim_api_key is configured.
from miramedia.subtitles.arr_shim import (  # noqa: E402
    SHIM_PATH_PREFIXES,
    radarr_shim_legacy_router,
    radarr_shim_router,
    sonarr_shim_legacy_router,
    sonarr_shim_router,
)

app.include_router(sonarr_shim_router)
app.include_router(sonarr_shim_legacy_router)
app.include_router(radarr_shim_router)
app.include_router(radarr_shim_legacy_router)

# Prometheus metrics. The instrumentator hooks into the parent ``app``
# (it needs the live ASGI middleware stack to time requests) and exposes
# the scrape endpoint on the same ``app`` — its ``.expose()`` helper calls
# ``add_route(path, route, include_in_schema=...)`` which only works on
# ``FastAPI``/``Starlette`` apps, not an ``APIRouter``. We still want the
# scrape URL under the ``/api/v1`` prefix so reverse-proxy ACLs that gate
# the API path also gate metrics, so the path is hard-coded here.
# Healthcheck + SSE stream are excluded — they're hit every second and
# would dominate the histogram with noise. include_in_schema=False keeps
# /metrics out of the OpenAPI spec (and therefore the Scalar docs).
# Default: deny — only superusers may scrape. Set misc.metrics_public=true
# to allow unauthenticated access (useful when Prometheus has no credentials
# and the endpoint is firewalled from end-users).
Instrumentator(
    excluded_handlers=["/api/v1/health", "/api/v1/metrics", "/api/v1/events/stream"],
    should_group_status_codes=True,
).instrument(app).expose(
    app,
    endpoint="/api/v1/metrics",
    include_in_schema=False,
    dependencies=[Depends(require_metrics_access)],
)
# The library makes the route, so the mark comes after it.
for _route in app.routes:
    if isinstance(_route, APIRoute) and _route.path == "/api/v1/metrics":
        token_scope(SCOPE_OPS_READ)(_route.endpoint)

app.include_router(api_app)


# Serve the SPA shell for unmatched frontend routes. Next.js static export
# emits per-route HTML files at known paths; dynamic routes (UUID segments)
# emit a single `_shell/index.html` that the client router resolves via
# `useParams()`. The 404 handler rewrites UUID paths to that shell so the
# backend doesn't have to know about every show/movie ID.
import re  # noqa: E402 — deferred to avoid circular import / startup ordering

_UUID_RE = re.compile(
    r"^/dashboard/(shows|movies|watchlists)/[0-9a-fA-F-]{8,}(?:/[0-9a-fA-F-]{8,})?/?$"
)

# Asset-shaped requests must 404 instead of receiving the SPA shell. Handing a
# 200 text/html body to a request for a hashed JS chunk makes the browser fail
# to parse it as a script; Next's chunk-load recovery then reloads the document,
# gets the same (cached) HTML naming the same missing chunk, and the page
# reload-loops forever. A real 404 lets the router fall back to a clean
# navigation instead.
_STATIC_ASSET_SUFFIXES = (
    ".avif",
    ".css",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".map",
    ".mjs",
    ".otf",
    ".png",
    ".svg",
    ".ttf",
    ".txt",
    ".wasm",
    ".webmanifest",
    ".webp",
    ".woff",
    ".woff2",
    ".xml",
)


# HTML shells and the App Router's RSC payloads name the hashed chunks of one
# specific build. Cached past a deploy they point at chunks that no longer
# exist. Always revalidate them; only the hashed assets themselves are
# immutable.
_SPA_DOCUMENT_CACHE_CONTROL = "no-cache"
_SPA_DOCUMENT_HEADERS = {"Cache-Control": _SPA_DOCUMENT_CACHE_CONTROL}


def _is_spa_document(path: str, media_type: str | None) -> bool:
    """True for the HTML shells and RSC payloads that name build-specific chunks."""
    if not path or path.endswith((".html", ".txt", "/")):
        return True
    return bool(media_type) and media_type.startswith("text/html")


# Client-side navigations into a dynamic route fetch that route's RSC payload
# (``__next._tree.txt``, ``__next.!….__PAGE__.txt``, ``index.txt``) next to the
# UUID path. Those files only exist under the ``_shell`` directory the static
# export emitted, so without this rewrite the request fell through to the HTML
# shell: the router got markup where it expected an RSC stream, gave up on the
# client-side navigation and reloaded the document — which prefetched the same
# payload again, reload-looping the tab.
_DYNAMIC_PAYLOAD_RE = re.compile(
    r"^/dashboard/(?P<media_type>shows|movies|watchlists)/[0-9a-fA-F-]{8,}"
    r"(?P<nested>/[0-9a-fA-F-]{8,})?/(?P<filename>[^/]+\.[A-Za-z0-9]+)$"
)


def _dynamic_shell_payload(path: str) -> Path | None:
    """Map a dynamic-route payload request onto the exported ``_shell`` file."""
    match = _DYNAMIC_PAYLOAD_RE.match(path)
    if match is None:
        return None
    filename = match.group("filename")
    if "\\" in filename or filename.startswith("."):
        return None

    shell_dir = Path(FRONTEND_FILES_DIR) / "dashboard" / match.group("media_type")
    shell_dir = shell_dir / "_shell"
    if match.group("nested"):
        shell_dir = shell_dir / "_shell"

    candidate = shell_dir / filename
    try:
        root = Path(FRONTEND_FILES_DIR).resolve()
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return None
    return resolved


def _spa_page(page: str, *, status_code: int = 200) -> FileResponse:
    return FileResponse(
        page,
        status_code=status_code,
        headers=_SPA_DOCUMENT_HEADERS | page_headers(Path(page)),
    )


def _is_static_asset_request(path: str) -> bool:
    """True when *path* asks for a file, not an SPA route."""
    if path.startswith("/_next/"):
        return True
    return path.rsplit("/", 1)[-1].lower().endswith(_STATIC_ASSET_SUFFIXES)


@app.exception_handler(404)
async def not_found_handler(request: Request, exc: Exception) -> Response:
    path = _path_without_prefix(request)
    # An API client parses each body as JSON and shows the reason of the route.
    if path.startswith(("/api/", *SHIM_PATH_PREFIXES)):
        return JSONResponse(
            {"detail": getattr(exc, "detail", "Not Found")}, status_code=404
        )
    if DISABLE_FRONTEND_MOUNT:
        return Response(content="Not Found", status_code=404)
    # Serve the dynamic route's exported RSC payload before anything else —
    # answering these with HTML is what reload-loops the browser.
    payload = _dynamic_shell_payload(path)
    if payload is not None:
        return FileResponse(payload, headers=_SPA_DOCUMENT_HEADERS)
    # Rewrite UUID detail paths to the dynamic-route shell index.html
    match = _UUID_RE.match(path)
    if match:
        media_type = match.group(1)
        # Count UUIDs to decide season vs show shell
        uuid_count = len(
            re.findall(r"[0-9a-fA-F-]{8,}", path[len(f"/dashboard/{media_type}/") :])
        )
        if media_type == "shows" and uuid_count >= 2:
            shell = f"{FRONTEND_FILES_DIR}/dashboard/shows/_shell/_shell/index.html"
        else:
            shell = f"{FRONTEND_FILES_DIR}/dashboard/{media_type}/_shell/index.html"
        if Path(shell).is_file():  # noqa: ASYNC240 — cheap stat, intentional
            return _spa_page(shell)
    # The page of an unknown address. An asset request must not get HTML.
    if not _is_static_asset_request(path):
        page = f"{FRONTEND_FILES_DIR}/_not-found/index.html"
        if Path(page).is_file():  # noqa: ASYNC240 — cheap stat, intentional
            return _spa_page(page, status_code=404)
    return Response(content="Not Found", status_code=404)


@app.exception_handler(Exception)
async def unhandled_error_handler(_request: Request, _exc: Exception) -> Response:
    response = PlainTextResponse("Internal Server Error", status_code=500)
    apply_security_headers(response.headers)
    return response


# Static frontend mounted at root LAST so explicit /api/* routes win route
# resolution. Without this ordering the mount would shadow API endpoints.
class CachedStaticFiles(StaticFiles):
    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        # Memoize which precompressed variants (.br / .gz) exist per asset so we
        # resolve them once instead of on every request. Frontend bundles are
        # immutable for the process lifetime, so a stale entry is not a concern.
        self._precompressed: dict[str, dict[str, Path]] = {}

    def _variants_for(self, path: str) -> dict[str, Path]:
        cached = self._precompressed.get(path)
        if cached is None:
            cached = {}
            for encoding, suffix in (("br", ".br"), ("gzip", ".gz")):
                try:
                    # Same containment and symlink rules as the plain file.
                    full_path, _ = self.lookup_path(f"{path}{suffix}")
                except (OSError, ValueError):
                    # The plain lookup answers unusable names.
                    continue
                variant = Path(full_path)
                if variant.is_file():
                    cached[encoding] = variant
            # Misses stay out: clients choose the paths, so they are unbounded.
            if cached:
                self._precompressed[path] = cached
        return cached

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await self._get_response(path, scope)
        if response.status_code == 404:
            # Starlette answers with the exported 404.html. The handler above also
            # knows the detail pages, which have no file for each title.
            raise HTTPException(status_code=404)
        if isinstance(response, FileResponse):
            page = Path(str(response.path))
            if page.suffix in (".br", ".gz"):
                page = page.with_suffix("")
            if page.suffix == ".html":
                response.headers.update(page_headers(page))
        return response

    @staticmethod
    def _set_cache_control(resp: Response, path: str, media_type: str | None) -> None:
        # Next.js hashed chunks under /_next/static/ are immutable forever.
        if path.startswith("_next/static/") or "/_next/static/" in path:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif path.endswith((".woff2", ".woff", ".ico", ".svg")):
            resp.headers["Cache-Control"] = "public, max-age=604800"
        elif _is_spa_document(path, media_type):
            resp.headers["Cache-Control"] = _SPA_DOCUMENT_CACHE_CONTROL

    async def _get_response(self, path: str, scope: Scope) -> Response:
        headers = Headers(scope=scope)
        if not path.endswith((".br", ".gz")):
            variants = self._variants_for(path)
            encoding = None
            compressed_path = None
            if "br" in headers.get("accept-encoding", "") and "br" in variants:
                encoding = "br"
                compressed_path = variants["br"]
            if (
                compressed_path is None
                and "gzip" in headers.get("accept-encoding", "")
                and "gzip" in variants
            ):
                encoding = "gzip"
                compressed_path = variants["gzip"]
            if compressed_path is not None and encoding is not None:
                media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
                stat_result = await anyio.to_thread.run_sync(os.stat, compressed_path)
                resp = FileResponse(
                    compressed_path, media_type=media_type, stat_result=stat_result
                )
                resp.headers["Content-Encoding"] = encoding
                resp.headers["Vary"] = "Accept-Encoding"
                self._set_cache_control(resp, path, media_type)
                # Preserve StaticFiles' conditional-request behavior (304) that the
                # custom precompressed branch would otherwise bypass.
                if self.is_not_modified(resp.headers, headers):
                    return NotModifiedResponse(resp.headers)
                return resp
        resp = await super().get_response(path, scope)
        self._set_cache_control(resp, path, resp.headers.get("content-type"))
        return resp


if not DISABLE_FRONTEND_MOUNT:
    app.mount(
        "/",
        CachedStaticFiles(
            directory=FRONTEND_FILES_DIR,
            html=True,
            follow_symlink=FRONTEND_FOLLOW_SYMLINKS,
        ),
        name="frontend",
    )
    log.debug("Mounted frontend at / from %s", FRONTEND_FILES_DIR)
else:
    log.info("Frontend mounting disabled (DISABLE_FRONTEND_MOUNT is set)")


register_exception_handlers(app)

if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=5049,
        log_config=LOGGING_CONFIG,
        # ``LiveProxyHeadersMiddleware`` reads the trusted proxies.
        proxy_headers=False,
    )
