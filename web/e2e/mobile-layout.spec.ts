import { expect, test } from "@playwright/test";
import { createEncodeMockState, encodeApiRoutes } from "./encode-fixtures";
import { installApiMock, unnamedControls } from "./fixtures";
import { createSettingsMockState, settingsApiRoutes } from "./settings-fixtures";
import { SHOW_ID, createWatchlistMockState, watchlistApiRoutes } from "./watchlist-fixtures";

// Mobile layout guard: every dashboard route must fit the phone viewport with
// no horizontal overflow (portrait and landscape projects). Mocked `/api/**`
// only; unhandled endpoints answer 501 and pages render their error/empty
// state, which must also not overflow.

const ROUTES = [
  "/dashboard/",
  "/dashboard/shows/",
  "/dashboard/movies/",
  "/dashboard/torrents/",
  "/dashboard/imports/",
  "/dashboard/requests/",
  "/dashboard/system/logs/",
  "/dashboard/system/settings/",
  "/dashboard/system/settings/?tab=libraries",
  "/dashboard/system/settings/?tab=encodes",
  "/dashboard/system/status/?tab=encode",
  "/dashboard/system/status/",
  "/dashboard/encodes/",
  `/dashboard/shows/${SHOW_ID}/`,
  "/dashboard/discover/",
  "/dashboard/shows/add/",
  "/dashboard/movies/add/",
  "/dashboard/watchlists/",
  "/dashboard/watchlists/upcoming/",
  "/dashboard/watchlists/watch-next/",
  "/dashboard/notifications/",
  "/dashboard/account/settings/",
  "/dashboard/system/users/",
  "/dashboard/system/indexers/",
];

const listRoutes = {
  "GET /api/v1/prune/preview": () => ({ body: { eligible_count: 0, selected: [], volumes: [] } }),
  "GET /api/v1/prune/runs": () => ({ body: [] }),
  ...encodeApiRoutes(createEncodeMockState()),
  "GET /api/v1/shows": () => ({ body: [] }),
  "GET /api/v1/movies": () => ({ body: [] }),
  "GET /api/v1/torrents": () => ({ body: [] }),
  "GET /api/v1/imports/queue": () => ({ body: { total: 0, offset: 0, limit: 200, items: [] } }),
  "GET /api/v1/requests": () => ({ body: [] }),
  "GET /api/v1/system/logs": () => ({ body: { items: [], total: 0 } }),
  "GET /api/v1/diagnostics/storage": () => ({
    body: {
      generated_at: new Date().toISOString(),
      integrity_check_enabled: false,
      integrity_check_interval_hours: 168,
      freshness_note: "",
      missing_checked_at: null,
      counts: {
        imported: 0,
        healthy: 0,
        unknown: 0,
        corrupt: 0,
        orphaned: 0,
        pending: 0,
        missing: 0,
      },
      libraries: [],
      unconfigured_library_names: [],
      volumes: [],
    },
  }),
  "GET /api/v1/diagnostics/storage/files": () => ({
    body: { items: [], total: 0, offset: 0, limit: 50, next_offset: null },
  }),
  "GET /api/v1/diagnostics/database": () => ({
    body: {
      generated_at: new Date().toISOString(),
      host: "localhost",
      port: 5432,
      name: "miramedia",
      user: "miramedia",
      connections: [],
      pools: [],
      largest_tables: [],
    },
  }),
  "GET /api/v1/diagnostics/scheduler": () => ({
    body: {
      generated_at: new Date().toISOString(),
      tasks: [],
      schedules_loaded: false,
    },
  }),
};

test("mobile layout: More sheet shows Status for superusers", async ({ page }) => {
  const state = createWatchlistMockState();
  state.session.loggedOut = false;
  await installApiMock(page, { ...watchlistApiRoutes(state), ...listRoutes });

  await page.goto("/dashboard/");
  await expect(page).not.toHaveURL(/\/login\/?$/);
  await page.getByRole("button", { name: "More", exact: true }).click();
  const status = page.getByRole("link", { name: "Status", exact: true });
  await status.scrollIntoViewIfNeeded();
  await expect(status).toBeVisible();
});

test("mobile layout: bottom sheet opens in the viewport and closes", async ({ page }) => {
  const state = createWatchlistMockState();
  state.session.loggedOut = false;
  await installApiMock(page, { ...watchlistApiRoutes(state), ...listRoutes });
  await page.goto("/dashboard/system/logs/");
  await expect(page).not.toHaveURL(/\/login\/?$/);

  const sheet = page.getByRole("dialog", { name: "Filter logs" });
  const open = async () => {
    await page.getByRole("button", { name: /Filters/ }).click();
    await expect(sheet).toBeVisible();
  };

  await open();
  const viewport = page.viewportSize()!;
  // A bottom sheet: after its slide-in it sits on the bottom edge, inside the
  // viewport width.
  await expect
    .poll(async () => {
      const box = await sheet.boundingBox();
      return box ? Math.round(box.y + box.height) : null;
    })
    .toBe(viewport.height);
  const box = (await sheet.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);

  await page.keyboard.press("Escape");
  await expect(sheet).toBeHidden();

  await open();
  // Tap the backdrop above the sheet.
  await page.mouse.click(viewport.width / 2, 10);
  await expect(sheet).toBeHidden();
});

test("mobile layout: dialog sheets span the full width", async ({ page }) => {
  const state = createWatchlistMockState();
  state.session.loggedOut = false;
  await installApiMock(page, { ...watchlistApiRoutes(state), ...listRoutes });
  await page.goto("/dashboard/torrents/");
  // Add Torrent is a ResponsiveDialog whose desktop classes include w-fit.
  await page.getByTestId("add-torrent-trigger").click();
  const sheet = page.getByRole("dialog", { name: "Add Torrent" });
  await expect(sheet).toBeVisible();
  const viewport = page.viewportSize()!;
  await expect
    .poll(async () => {
      const box = await sheet.boundingBox();
      return box ? [Math.round(box.x), Math.round(box.width)] : null;
    })
    .toEqual([0, viewport.width]);
});

for (const route of ROUTES) {
  test(`mobile layout: ${route} has no horizontal overflow`, async ({ page }) => {
    const state = createWatchlistMockState();
    // The watchlist state boots logged-out (its own spec drives the login
    // form); flip it so `/users/me` answers 200 and the dashboard shell renders
    // instead of redirecting every route to `/login/`.
    state.session.loggedOut = false;
    // Settings must load the real editor (tabs + form). The watchlist stub
    // only answers GET /settings with a partial body and leaves schema as 501,
    // which renders the error empty state and misses the overflow.
    const routes = { ...watchlistApiRoutes(state), ...listRoutes };
    if (route.startsWith("/dashboard/system/settings/")) {
      Object.assign(routes, settingsApiRoutes(createSettingsMockState()));
    }
    await installApiMock(page, routes);

    await page.goto(route);
    await expect(page).not.toHaveURL(/\/login\/?$/);
    await expect(page.locator("[data-slot=sidebar-inset]").first()).toBeVisible();
    // Let data queries settle so late-rendering content is measured too.
    await page.waitForLoadState("networkidle");
    if (route.startsWith("/dashboard/system/settings/")) {
      await expect(page.getByRole("tab", { name: "General" })).toBeVisible();
      await expect(page.getByRole("tab", { name: "Authentication" })).toBeVisible();
    }

    // One page heading and one main landmark, and a name for each control.
    await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1);
    await expect(page.getByRole("main")).toHaveCount(1);
    expect(await unnamedControls(page)).toEqual([]);

    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    // Compare against clientWidth, not innerWidth: overflowing content expands
    // the layout viewport, so innerWidth grows to match scrollWidth and hides
    // the bug (settings tab strip was ~1200px on a 430px phone).
    expect(overflow.scrollWidth, `document wider than viewport on ${route}`).toBeLessThanOrEqual(
      overflow.clientWidth,
    );
  });
}
