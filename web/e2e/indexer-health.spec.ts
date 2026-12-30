import { test, expect, type Page } from "@playwright/test";
import { installApiMock } from "./fixtures";

test.use({ serviceWorkers: "block", acceptDownloads: false, permissions: [] });

const now = Date.parse("2026-12-26T10:00:00Z");
const endpoint = "/api/v1/indexers/sites";
const site = (n: number, name: string, reason: string) => ({
  id: `10101010-1111-4444-8222-22222222222${n}`,
  site_type: "torznab",
  name,
  url: `https://example.test/private-passkey/${n}?apikey=example-secret`,
  supports_tv: true,
  supports_movies: true,
  enabled: true,
  priority: 100,
  health: [
    {
      operation: "search",
      last_reason: reason,
      last_valid_at: new Date(now - 120000).toISOString(),
      last_empty_at: reason === "empty" ? new Date(now - 120000).toISOString() : null,
      rate_limited_until: reason === "rate_limit" ? new Date(now + 60000).toISOString() : null,
      next_allowed_at: reason === "empty" ? null : new Date(now + 60000).toISOString(),
      mismatch_count: reason === "review" ? 2 : 0,
      consecutive_failures: reason === "empty" ? 0 : 2,
      report: {
        status: reason,
        container: "rss",
        rows: reason === "empty" ? 0 : 4,
        accepted: 0,
        missing: reason === "review" ? ["size"] : [],
      },
      baseline: { status: "valid", container: "rss", rows: 4, accepted: 4, parser_revision: 1 },
    },
  ],
});

async function load(page: Page) {
  let repaired = false;
  const bad = site(1, "Serials", "review");
  const limited = site(2, "Wait", "rate_limit");
  await page.clock.install({ time: new Date(now) });
  const stream = `${endpoint}/${bad.id}/test/stream`;
  const api = await installApiMock(page, {
    "GET /api/v1/system/settings": () => ({ body: {} }),
    "GET /api/v1/saved-views": () => ({ body: [] }),
    [`GET ${endpoint}`]: () => ({
      body: [
        repaired ? site(1, "Serials", "empty") : bad,
        limited,
        site(3, "Movie", "empty"),
        site(4, "Account", "authentication"),
      ],
    }),
    [`GET ${stream}`]: () => {
      repaired = true;
      return {
        contentType: "text/event-stream",
        body: 'event: result\ndata: {"message":"Test passed","success":true}\n\nevent: done\ndata: {}\n\n',
      };
    },
  });
  await page.goto("/dashboard/system/indexers/");
  await expect(
    page.getByRole("button", { name: "Check details for Serials, Review" }),
  ).toBeVisible();
  return { api, stream };
}

test("distinguishes rejected rows from zero results and refreshes after a manual check", async ({
  page,
}) => {
  const { api, stream } = await load(page);
  await expect(
    page.getByRole("button", { name: "Check details for Movie, No matches" }),
  ).toBeVisible();
  await expect(page.getByText(/private-passkey|example-secret/)).toHaveCount(0);
  const review = page.getByRole("button", { name: "Check details for Serials, Review" });
  await review.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Missing or invalid fields · size")).toBeVisible();
  await dialog.getByText("Compare responses").click();
  await expect(dialog.getByText("Connected → RSS channel found → 4 rows → 4 valid")).toBeVisible();
  expect(api.calls.filter((req) => req.pathname === stream)).toHaveLength(0);
  await dialog.getByRole("button", { name: "Test connection" }).click();
  await expect(dialog.getByText("No matches")).toBeVisible();
  expect(api.calls.filter((req) => req.pathname === stream)).toHaveLength(1);
  expect(api.unhandled).toEqual([]);
});

test("a rate limit blocks all test actions until its deadline", async ({ page }) => {
  const { api } = await load(page);
  await expect(page.getByRole("button", { name: "Test Wait", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Check details for Wait, Rate limit" }).click();
  const button = page.getByRole("dialog").getByRole("button", { name: "Test connection" });
  await expect(button).toBeDisabled();
  await page.clock.fastForward(60100);
  await expect(button).toBeEnabled();
  expect(api.calls.filter((req) => req.pathname.endsWith("/test/stream"))).toHaveLength(0);
});

test("an expired account gives an owner action without contacting a tracker", async ({ page }) => {
  const external: string[] = [];
  page.on("request", (req) => {
    if (new URL(req.url()).hostname === "example.test") external.push(req.method());
  });
  await load(page);
  await page.getByRole("button", { name: "Check details for Account, Sign in again" }).click();
  await expect(page.getByText("Sign in again or update the API key in Edit.")).toBeVisible();
  expect(external).toEqual([]);
});

test("the admin accepts only a reviewed response on a small screen", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const changed = site(5, "Parser", "empty");
  const key = "c".repeat(64);
  const review = `${endpoint}/${changed.id}/health/review`;
  let accepted = false;
  const api = await installApiMock(page, {
    "GET /api/v1/system/settings": () => ({ body: {} }),
    "GET /api/v1/saved-views": () => ({ body: [] }),
    [`GET ${endpoint}`]: () => ({
      body: [
        {
          ...changed,
          health: [
            {
              ...changed.health[0],
              last_reason: "results",
              review_id: accepted ? null : key,
              report: {
                status: "valid",
                container: "rss",
                rows: 4,
                accepted: 4,
                parser_revision: 2,
              },
              baseline: { ...changed.health[0].baseline, parser_revision: accepted ? 2 : 1 },
            },
          ],
        },
      ],
    }),
    [`POST ${review}`]: () => {
      accepted = true;
      return { status: 204 };
    },
  });
  await page.goto("/dashboard/system/indexers/");
  await page.getByRole("button", { name: "Check details for Parser, Review parser" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText(/Parser revision 2 returned valid rows/)).toBeVisible();
  expect(api.calls.some((req) => req.pathname === review)).toBe(false);
  await dialog.getByText("Compare responses").click();
  await dialog.getByRole("button", { name: "Accept revision" }).click();
  await expect(dialog.getByText("Healthy")).toBeVisible();
  const writes = api.calls.filter((req) => req.pathname === review);
  expect(writes).toHaveLength(1);
  expect(JSON.parse(writes[0].postData!)).toEqual({ operation: "search", review_id: key });
  expect(api.unhandled).toEqual([]);
});
