import { realpathSync } from "node:fs";
import { extname, resolve, sep } from "node:path";
import type { Page, Request } from "@playwright/test";

// Deterministic API/auth interception for the browser smoke suite.
//
// No backend runs: every `/api/**` request is answered here. A request whose
// `METHOD /pathname` has no registered handler is recorded in `unhandled` and
// answered with 501, so a spec that asserts `expect(mock.unhandled).toEqual([])`
// fails the moment a page grows a new, unstubbed API dependency — fixtures can
// never silently mask one.

export interface FulfillSpec {
  status?: number;
  /** JSON-serializable body, or a raw string when `contentType` is set. */
  body?: unknown;
  contentType?: string;
  headers?: Record<string, string>;
}

export type ApiHandler = (req: Request) => FulfillSpec | Promise<FulfillSpec>;

export interface RecordedCall {
  method: string;
  pathname: string;
  url: string;
  postData: string | null;
  /** Request Content-Type header when present (form-encoded login, etc.). */
  contentType: string | null;
}

export interface ApiMock {
  /** `METHOD /pathname` keys that had no handler. */
  unhandled: string[];
  /** Every intercepted `/api/**` request, in order. */
  calls: RecordedCall[];
  /** First recorded call matching `METHOD /pathname`, if any. */
  find: (key: string) => RecordedCall | undefined;
}

export interface SessionUser {
  id: string;
  email: string;
  is_superuser?: boolean;
}

/** Mutable auth session for multi-user browser scenarios. */
export interface AuthSessionState {
  current: SessionUser;
  usersByEmail: Record<string, SessionUser>;
  loggedOut: boolean;
}

export function createAuthSessionState(
  users: SessionUser[],
  initialEmail: string,
): AuthSessionState {
  const usersByEmail = Object.fromEntries(users.map((user) => [user.email, user]));
  const current = usersByEmail[initialEmail];
  if (!current) {
    throw new Error(`Unknown initial user email: ${initialEmail}`);
  }
  return { current, usersByEmail, loggedOut: false };
}

function sessionUserBody(user: SessionUser) {
  return {
    id: user.id,
    email: user.email,
    is_active: true,
    is_superuser: user.is_superuser ?? true,
    is_verified: true,
    last_login_at: null,
    movie_libraries: null,
    show_libraries: null,
  };
}

/** Per-user `/users/me` and cookie login/logout handlers (merged over shell routes). */
export function sessionAuthRoutes(state: AuthSessionState): Record<string, ApiHandler> {
  return {
    "GET /api/v1/users/me": () => {
      if (state.loggedOut) {
        return { status: 401, body: { detail: "Unauthorized" } };
      }
      return { body: sessionUserBody(state.current) };
    },
    "POST /api/v1/auth/cookie/login": (req) => {
      const body = new URLSearchParams(req.postData() ?? "");
      const username = body.get("username") ?? "";
      const user = state.usersByEmail[username];
      if (!user) {
        return { status: 400, body: { detail: "LOGIN_BAD_CREDENTIALS" } };
      }
      state.current = user;
      state.loggedOut = false;
      return { status: 204 };
    },
    "POST /api/v1/auth/cookie/logout": () => {
      state.loggedOut = true;
      return { status: 204 };
    },
  };
}

export interface AuthEntryOptions {
  /** OIDC provider display names rendered on the login card. */
  oauthProviders?: string[];
  /** When true, the signup link is shown. Defaults to false. */
  allowRegistration?: boolean;
  /** False renders the OIDC-only login card. Defaults to true. */
  passwordLogin?: boolean;
  /** True while no account exists: the login pages go to the setup page. */
  setupRequired?: boolean;
  /**
   * Override the authenticated `/users/me` shell baseline before first
   * navigation. Pass `unauthorizedMe` for login-entry specs that must not look
   * authenticated if something accidentally calls `/users/me`.
   */
  me?: ApiHandler;
}

/** 401 `/users/me` — use via `authEntryRoutes({ me: unauthorizedMe })`. */
export const unauthorizedMe: ApiHandler = () => ({
  status: 401,
  body: { detail: "Unauthorized" },
});

/**
 * Unauthenticated entry routes merged over the authenticated shell.
 *
 * Does not weaken shell defaults: callers opt in per-spec. Auth metadata is
 * always registered; `/users/me` is only replaced when `me` is provided.
 */
export function authEntryRoutes(options: AuthEntryOptions = {}): Record<string, ApiHandler> {
  const routes: Record<string, ApiHandler> = {
    "GET /api/v1/auth/metadata": () => ({
      body: {
        oauth_providers: options.oauthProviders ?? [],
        allow_registration: options.allowRegistration ?? false,
        password_login: options.passwordLogin ?? true,
        password_reset: true,
      },
    }),
    "GET /api/v1/auth/setup": () => ({
      body: { setup_required: options.setupRequired ?? false },
    }),
  };
  if (options.me) {
    routes["GET /api/v1/users/me"] = options.me;
  }
  return routes;
}

// Baseline shell endpoints the authenticated dashboard mounts before any
// page-specific data. A verified superuser satisfies the AuthGate; the rest
// keep the sidebar / providers from erroring.
/** Feature flags the shell mock reports; spread it to change one flag in a spec. */
export const SHELL_FEATURES = {
  requests: false,
  subtitles: false,
  notifications: true,
  watchlists: true,
  custom_lists: true,
  watch_next: true,
  watch_next_include_specials: false,
  upcoming: true,
  upcoming_default_past_days: 0,
  upcoming_default_future_days: 30,
  continue_watching: true,
  streaming: true,
};

function shellRoutes(): Record<string, ApiHandler> {
  return {
    "GET /api/v1/users/me": () => ({
      body: {
        id: "00000000-0000-0000-0000-000000000001",
        email: "smoke@example.com",
        is_active: true,
        is_superuser: true,
        is_verified: true,
        last_login_at: null,
        movie_libraries: null,
        show_libraries: null,
      },
    }),
    // The login pages ask whether the first administrator is still missing.
    "GET /api/v1/auth/setup": () => ({ body: { setup_required: false } }),
    "GET /api/v1/dashboard/summary": () => ({ body: {} }),
    "GET /api/v1/features": () => ({ body: SHELL_FEATURES }),
    // Dashboard home always mounts Continue Watching.
    "GET /api/v1/playback/continue": () => ({ body: [] }),
    "GET /api/v1/playback/watch-next": () => ({ body: [] }),
    "GET /api/v1/watchlists": () => ({ body: [] }),
    "GET /api/v1/playback/watched": (req) => {
      const url = new URL(req.url());
      return {
        body: {
          media_kind: url.searchParams.get("media_kind"),
          media_id: url.searchParams.get("media_id"),
          watched: false,
          source: null,
          watched_at: null,
        },
      };
    },
    "GET /api/v1/system/version": () => ({ body: { version: "smoke-test" } }),
    "GET /api/v1/system/updates": () => ({ body: { enabled: false } }),
    // web-vitals beacon fired on load; accept and ignore.
    "POST /api/v1/analytics/vitals": () => ({ status: 204 }),
    "GET /api/v1/notifications/unread-count": () => ({ body: { unread: 0 } }),
    // The live event stream: answer with an empty, closed SSE response so the
    // EventSource opens without hanging the route handler.
    "GET /api/v1/events/stream": () => ({
      contentType: "text/event-stream",
      body: "",
    }),
  };
}

/**
 * Resolve an exact `METHOD /pathname` handler, or a safe prefix pattern
 * `METHOD /prefix/*` when `pathname` is under that prefix (static images,
 * stream byte ranges, etc.). Exact keys always win.
 */
export function resolveApiHandler(
  table: Record<string, ApiHandler>,
  method: string,
  pathname: string,
): ApiHandler | undefined {
  const exact = table[`${method} ${pathname}`];
  if (exact) return exact;

  for (const [key, handler] of Object.entries(table)) {
    const space = key.indexOf(" ");
    if (space < 0) continue;
    const keyMethod = key.slice(0, space);
    const pattern = key.slice(space + 1);
    if (keyMethod !== method || !pattern.endsWith("/*")) continue;
    const prefix = pattern.slice(0, -1); // "/api/v1/static/image/"
    if (pathname.startsWith(prefix)) return handler;
  }
  return undefined;
}

/**
 * Install `/api/**` interception on `page`. `routes` is merged over the shell
 * baseline (page-specific keys win). Call before the first navigation.
 */
export async function installApiMock(
  page: Page,
  routes: Record<string, ApiHandler>,
): Promise<ApiMock> {
  if (process.env.PLAYWRIGHT_STATIC_EXPORT === "1") {
    // See scripts/screenshots/render.mjs. Page-level API mocks take precedence.
    const root = realpathSync(resolve("out"));
    await page.context().route("**/*", async (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== "https://demo.invalid") return route.abort();
      try {
        const path = decodeURIComponent(url.pathname).replace(
          /\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b/g,
          "_shell",
        );
        // A hard navigation can omit the final slash, for example after login.
        const document = route.request().isNavigationRequest() && !extname(path);
        const file = realpathSync(resolve(root, "." + path, document ? "index.html" : ""));
        if (file.startsWith(root + sep)) return await route.fulfill({ path: file });
      } catch {
        // Missing routes and external destinations always fail closed.
      }
      return route.abort();
    });
  }
  const table = { ...shellRoutes(), ...routes };
  const mock: ApiMock = {
    unhandled: [],
    calls: [],
    find: (key) => mock.calls.find((c) => `${c.method} ${c.pathname}` === key),
  };

  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const pathname = new URL(req.url()).pathname;
    const key = `${req.method()} ${pathname}`;
    mock.calls.push({
      method: req.method(),
      pathname,
      url: req.url(),
      postData: req.postData(),
      contentType: req.headers()["content-type"] ?? null,
    });

    const handler = resolveApiHandler(table, req.method(), pathname);
    if (!handler) {
      mock.unhandled.push(key);
      await route.fulfill({
        status: 501,
        contentType: "application/json",
        body: JSON.stringify({ detail: `unhandled ${key}` }),
      });
      return;
    }

    const spec = await handler(req);
    const isString = typeof spec.body === "string";
    await route.fulfill({
      status: spec.status ?? 200,
      contentType: spec.contentType ?? "application/json",
      headers: spec.headers,
      body:
        spec.body === undefined ? "" : isString ? (spec.body as string) : JSON.stringify(spec.body),
    });
  });

  return mock;
}

/** Controls that a screen reader announces without a name. */
export async function unnamedControls(page: Page): Promise<string[]> {
  const lines = (await page.locator("body").ariaSnapshot()).split("\n").map((line) => line.trim());
  const control = /^- (button|textbox|spinbutton|switch|checkbox|combobox|radio|tab|link)\b(?! ")/;
  return lines.flatMap((line, i) =>
    control.test(line) ? [`${line} (after: ${lines.slice(Math.max(0, i - 2), i).join(" ")})`] : [],
  );
}
