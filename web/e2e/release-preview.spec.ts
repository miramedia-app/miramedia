import { expect, test, type Page } from "@playwright/test";

import { installApiMock } from "./fixtures";
import { movieId, movieSearchRoutes } from "./release-fixtures";

const preview = {
  group_id: "10101010-1111-4444-8222-222222222223",
  title: "Sintel.2010.1080p.x264",
  size: 536_870_912,
  quality: 2,
  seeders: 17,
  score: 500,
  indexer: "Archive",
  age: 1,
  season: [],
  episode: [],
  seen_seconds: 120,
  source_count: 2,
};
const live = {
  id: "10101010-1111-4444-8222-222222222224",
  group_id: preview.group_id,
  title: preview.title,
  size: preview.size,
  quality: 2,
  seeders: 20,
  score: 500,
  indexer: "Live site",
  age: 1,
  season: [],
  episode: [],
  flags: [],
  usenet: false,
};

type StreamHarness = {
  searchStreams: string[];
  emitSearch: (type: string, data: unknown) => void;
};

async function openSearch(page: Page) {
  // Deliver named server events at precise points in the interaction. All
  // other EventSources and the download POST use the ordinary API fixtures.
  await page.addInitScript(() => {
    const harness = window as Window & typeof globalThis & StreamHarness;
    harness.searchStreams = [];
    window.EventSource = new Proxy(EventSource, {
      construct(Original, [url, init]) {
        if (new URL(url, location.href).pathname !== "/api/v1/torrents/search/stream") {
          return new Original(url, init);
        }
        const stream = new EventTarget() as EventSource;
        let state: number = Original.OPEN;
        Object.defineProperty(stream, "readyState", { get: () => state });
        stream.close = () => {
          state = Original.CLOSED;
        };
        harness.searchStreams.push(String(url));
        harness.emitSearch = (type, data) => {
          if (state === Original.CLOSED) return;
          if (type === "error") {
            stream.close();
            stream.onerror?.(new Event("error"));
          } else {
            stream.dispatchEvent(new MessageEvent(type, { data: JSON.stringify(data) }));
          }
        };
        return stream;
      },
    });
  });

  const api = await installApiMock(page, {
    ...movieSearchRoutes,
    "POST /api/v1/torrents/download": () => ({ body: {} }),
  });
  await page.goto(`/dashboard/movies/${movieId}/`);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Download a Movie" });
  const search = dialog.getByRole("button", { name: "Search", exact: true });
  const download = dialog.getByRole("button", { name: "Download", exact: true });
  const refresh = dialog.getByRole("button", { name: "Refresh", exact: true });
  const streams = () =>
    page.evaluate(() => (window as Window & typeof globalThis & StreamHarness).searchStreams);
  async function send(type: string, data: unknown = {}) {
    await page.evaluate(
      ({ type, data }) => {
        (window as Window & typeof globalThis & StreamHarness).emitSearch(type, data);
      },
      { type, data },
    );
  }
  return { api, dialog, search, download, refresh, send, streams };
}

test("empty and invalid searches never create a download action", async ({ page }) => {
  const { dialog, search, download, send, streams } = await openSearch(page);
  await dialog.getByText("Local filters", { exact: true }).click();
  await dialog.getByLabel("Words and phrases").fill("1080p|2160p -cam");
  await search.click();
  const url = new URL((await streams())[0]);
  expect(url.searchParams.get("filter_text")).toBe("1080p|2160p -cam");
  expect(url.searchParams.has("query_override")).toBe(false);
  await send("done");
  await expect(dialog.getByText("No torrents found.")).toBeVisible();
  await dialog.getByLabel("Words and phrases").fill("bad|");
  await search.click();
  await send("invalid_filter", { message: "Local filter, character 5. Enter a word." });
  await expect(dialog.getByText(/character 5/)).toBeVisible();
  await expect(download).toHaveCount(0);
});

test("a slow response replaces a preview once and keeps equal labels with distinct groups", async ({
  page,
}) => {
  const { dialog, search, download, refresh, send } = await openSearch(page);
  await search.click();
  await send("preview", { results: [preview] });
  await expect(dialog.getByText(/Previously seen.*2 sources/)).toBeVisible();
  await expect(refresh).toBeDisabled();
  await expect(download).toHaveCount(0);
  await send("results", { source: "Live site", results: [live, live] });
  await send("preview", { results: [preview] });
  await expect(refresh).toHaveCount(0);
  await expect(download).toHaveCount(1);
  await send("results", {
    source: "Other site",
    results: [{ ...live, group_id: "other", id: "another" }],
  });
  await send("done");
  await expect(download).toHaveCount(2);
});

test("an interrupted preview can refresh but cannot submit a download", async ({ page }) => {
  const { api, search, download, refresh, send, streams } = await openSearch(page);
  await search.click();
  await send("preview", { results: [preview] });
  await send("error");
  await expect(refresh).toBeEnabled();
  await refresh.click();
  await expect.poll(async () => (await streams()).length).toBe(2);
  const scopes = (await streams()).map((url) => new URL(url).searchParams.get("search_scope"));
  expect(scopes[0]).toBeTruthy();
  expect(scopes[1]).not.toBe(scopes[0]);
  await send("done");
  await expect(download).toHaveCount(0);
  expect(api.find("POST /api/v1/torrents/download")).toBeUndefined();
});

test("reopening a stream drops the old preview and action before new results", async ({ page }) => {
  const { search, download, refresh, send } = await openSearch(page);
  await search.click();
  await send("open");
  await send("preview", { results: [{ ...preview, group_id: "old-preview" }] });
  await send("results", { source: "First", results: [live] });
  await expect(download).toHaveCount(1);
  await expect(refresh).toHaveCount(1);
  await send("open");
  await expect(download).toHaveCount(0);
  await expect(refresh).toHaveCount(0);
  await send("results", { source: "Second", results: [{ ...live, id: "new", group_id: "fresh" }] });
  await send("done");
  await expect(download).toHaveCount(1);
});

test("the current source determines whether a seeder count is verified, estimated or unknown", async ({
  page,
}) => {
  const { dialog, search, send } = await openSearch(page);
  await search.click();
  const row = dialog.getByRole("row").filter({ hasText: live.title });
  async function update(flags: unknown, seeders: number | null) {
    await send("results", {
      source: "Custom Torznab",
      results: [{ ...live, flags, seeders }],
    });
  }
  await update(["freeleech", "estimated-seeders:12"], null);
  await expect(row.getByRole("cell", { name: "Estimated", exact: true })).toBeVisible();
  await expect(row.getByRole("cell", { name: "12", exact: true })).toHaveCount(0);
  for (const flags of [
    ["estimated-seeders:12x"],
    ["estimated-seeders:-3"],
    ["estimated-seeders:2147483648"],
    ["estimated-seeders:1", "estimated-seeders:2"],
    "estimated-seeders:4",
  ]) {
    await update(flags, null);
    await expect(row.getByRole("cell", { name: "—", exact: true })).toBeVisible();
  }
  await update(["estimated-seeders:0"], null);
  await expect(row.getByRole("cell", { name: "Estimated", exact: true })).toBeVisible();
  await update(["freeleech"], 12);
  await expect(row.getByRole("cell", { name: "12", exact: true })).toBeVisible();
  await expect(row.getByRole("cell", { name: "Estimated", exact: true })).toHaveCount(0);
  await send("done");
});

test("an update between pointer down and click preserves the selected result", async ({ page }) => {
  const { api, dialog, search, download, send } = await openSearch(page);
  await search.click();
  await send("results", { source: "Live site", results: [live] });
  await download.hover();
  await page.mouse.down();
  await send("results", {
    source: "New site",
    results: [{ ...live, id: "replacement", indexer: "New site" }],
  });
  await expect(dialog.getByText("New site", { exact: true })).toBeVisible();
  await page.mouse.up();
  await expect.poll(() => api.find("POST /api/v1/torrents/download")).toBeTruthy();
  const calls = api.calls.filter((request) => request.pathname === "/api/v1/torrents/download");
  expect(calls).toHaveLength(1);
  expect(JSON.parse(calls[0].postData ?? "{}").indexer_result_id).toBe(live.id);
});
