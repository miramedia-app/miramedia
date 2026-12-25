import { expect, test } from "@playwright/test";

import { installApiMock, type ApiHandler } from "./fixtures";
import { createSettingsMockState, settingsApiRoutes } from "./settings-fixtures";

const USER = "11111111-1111-4111-8111-111111111111";
const JELLYFIN_USER = "0123456789abcdef0123456789abcdef";

function routes(): Record<string, ApiHandler> {
  const state = createSettingsMockState();
  state.read.viewing_sync = {
    enabled: true,
    jellyfin: { url: "http://jellyfin:8096", api_key: "********", user_map: {} },
  };
  return {
    ...settingsApiRoutes(state),
    "GET /api/v1/users": () => ({
      body: [{ id: USER, email: "alex@film.test", is_active: true, is_superuser: false }],
    }),
    "GET /api/v1/viewing-sync/jellyfin-users": () => ({
      body: [{ id: JELLYFIN_USER, name: "Alex at home" }],
    }),
    "GET /api/v1/viewing-sync/runs": () => ({
      body: [
        {
          id: USER,
          connector: "jellyfin",
          started_at: "2026-10-01T17:57:00Z",
          finished_at: "2026-10-01T17:58:00Z",
          status: "partial",
          metrics: { users_mapped: 2, users_seen: 1, items_seen: 3, applied: 1 },
          error_redacted: "1 mapped users are not in Jellyfin.",
        },
      ],
    }),
    "GET /api/v1/viewing-sync/proposals": () => ({
      headers: { "x-total-count": "1" },
      body: [
        {
          id: USER,
          created_at: "2026-10-01T17:58:00Z",
          connector_user_id: JELLYFIN_USER,
          user_email: "alex@film.test",
          title: "The Circus",
          action: "set_derived_watched",
          reason: "remote_completed",
          position_ms: 0,
          duration_ms: 100,
          remote_at: "2026-10-01T16:00:00Z",
          applied_at: "2026-10-01T17:58:00Z",
        },
      ],
    }),
    "GET /api/v1/viewing-sync/quarantine": () => ({
      headers: { "x-total-count": "1" },
      body: [
        {
          id: USER,
          created_at: "2026-10-01T17:58:00Z",
          connector_user_id: JELLYFIN_USER,
          reason: "no_playable_file",
          item_type: "episode",
          title: "The Leap",
          year: null,
          series_name: "The Lightning Raider",
          season: 1,
          episode: 2,
          provider_ids: { imdb: "tt0010000" },
        },
      ],
    }),
  };
}

test("viewing sync: map a user, save, and read the results", async ({ page }) => {
  const mock = await installApiMock(page, routes());
  await page.goto("/dashboard/system/settings/");
  await page.getByRole("tab", { name: "Viewing Sync" }).click();

  await expect(page.getByText("1 mapped users are not in Jellyfin.")).toBeVisible();
  const proposal = page.getByRole("row").filter({ hasText: "The Circus" });
  await expect(proposal).toContainText("Mark as watched");
  await expect(proposal).toContainText("Written");
  await page.getByRole("tab", { name: "No match" }).click();
  await expect(page.getByText("The Lightning Raider S1E2 The Leap")).toBeVisible();

  await page.getByRole("button", { name: "Load users" }).click();
  await page.getByRole("combobox", { name: "Account of Alex at home" }).click();
  await page.getByRole("option", { name: "alex@film.test" }).click();
  await page.getByRole("switch", { name: /Import playback positions/ }).click();
  // A run uses the saved settings, so it waits for the save.
  await expect(page.getByRole("button", { name: "Run now" })).toBeDisabled();

  await page.getByRole("link", { name: "Movies", exact: true }).first().click();
  await expect(page.getByRole("alertdialog", { name: "Leave without saving?" })).toBeVisible();
  await page.getByRole("button", { name: "Stay" }).click();

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect.poll(() => mock.find("PUT /api/v1/system/settings")).toBeTruthy();
  const body = JSON.parse(mock.find("PUT /api/v1/system/settings")?.postData ?? "{}");
  expect(body.viewing_sync.apply_progress).toBe(true);
  expect(body.viewing_sync.jellyfin.user_map).toEqual({ [JELLYFIN_USER]: USER });
  await expect(page.getByRole("button", { name: "Run now" })).toBeEnabled();
});
