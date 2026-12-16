import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const mocks = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
}));

// API calls go through the generated client and global fetch.
type FetchCall = { url: string; method: string; body: unknown };
const fetchCalls: FetchCall[] = [];
const fetchReplies: Response[] = [];

function reply(status: number, body?: unknown): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

vi.stubGlobal("fetch", async (url: string, init: RequestInit = {}) => {
  fetchCalls.push({
    url,
    method: init.method ?? "GET",
    body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
  });
  const next = fetchReplies.shift();
  if (!next) throw new Error(`unexpected fetch ${url}`);
  return next;
});

beforeEach(() => {
  fetchCalls.length = 0;
  fetchReplies.length = 0;
});

vi.mock("sonner", () => ({
  toast: {
    error: mocks.error,
    success: mocks.success,
  },
}));

import {
  buildRemoveWatchlistItemMutationOptions,
  buildReorderWatchlistItemsMutationOptions,
  computeReorderVariables,
  fetchWatchNext,
  fetchWatchlistDetail,
  fetchWatchlists,
  watchlistKeys,
  addWatchlistItem,
} from "@/hooks/use-watchlists";
import type { WatchlistDetail, WatchlistItemView } from "@/lib/api/gen/models";
import { watchlistDetailViewState, watchlistItemIds } from "@/lib/watchlists";

function detail(id: string, items: WatchlistItemView[]): WatchlistDetail {
  return {
    id,
    name: "List",
    description: null,
    items,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function row(id: string, position: number): WatchlistItemView {
  return {
    id,
    position,
    media_kind: "movie",
    media_id: `media-${id}`,
    title: id,
    poster_media_id: `poster-${id}`,
    watched: false,
    watched_at: null,
    year: null,
    file_id: null,
    position_ms: null,
    duration_ms: null,
    show_id: null,
    season_number: null,
    episode_number: null,
    next_episode: null,
    show_status: null,
  };
}

function createClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

describe("watchlistKeys", () => {
  it("scopes list and detail queries", () => {
    expect(watchlistKeys.all).toEqual(["watchlists"]);
    expect(watchlistKeys.detail("abc")).toEqual(["watchlists", "abc"]);
  });
});

describe("fetchWatchlists", () => {
  it("loads summaries from the API", async () => {
    fetchReplies.push(reply(200, [{ id: "1", name: "A" }]));
    await expect(fetchWatchlists()).resolves.toEqual([{ id: "1", name: "A" }]);
    expect(fetchCalls).toEqual([{ url: "/api/v1/watchlists", method: "GET", body: undefined }]);
  });
});

describe("fetchWatchNext", () => {
  it("loads watch-next rows", async () => {
    fetchReplies.push(reply(200, []));
    await expect(fetchWatchNext()).resolves.toEqual([]);
    expect(fetchCalls).toEqual([
      { url: "/api/v1/playback/watch-next?limit=50", method: "GET", body: undefined },
    ]);
  });

  it("sends include_specials only when set", async () => {
    fetchReplies.push(reply(200, []));
    await fetchWatchNext(undefined, false, 10);
    expect(fetchCalls[0]?.url).toBe("/api/v1/playback/watch-next?limit=10&include_specials=false");
  });
});

describe("addWatchlistItem", () => {
  it("reports created vs already-present from status code", async () => {
    fetchReplies.push(reply(201, row("a", 0)));
    await expect(
      addWatchlistItem("list-1", { media_kind: "movie", media_id: "movie-1" }),
    ).resolves.toEqual({ item: row("a", 0), created: true });

    fetchReplies.push(reply(200, row("a", 0)));
    await expect(
      addWatchlistItem("list-1", { media_kind: "movie", media_id: "movie-1" }),
    ).resolves.toEqual({ item: row("a", 0), created: false });
  });
});

describe("buildRemoveWatchlistItemMutationOptions", () => {
  const watchlistId = "list-1";
  const items = [row("a", 0), row("b", 1)];

  it("optimistically removes an item and rolls back on error", async () => {
    const client = createClient();
    client.setQueryData(watchlistKeys.detail(watchlistId), detail(watchlistId, items));
    const options = buildRemoveWatchlistItemMutationOptions(client);

    const context = await options.onMutate?.({ watchlistId, itemId: "a" });
    expect(
      client.getQueryData<WatchlistDetail>(watchlistKeys.detail(watchlistId))?.items,
    ).toHaveLength(1);

    options.onError?.(new Error("boom"), { watchlistId, itemId: "a" }, context);
    expect(
      client.getQueryData<WatchlistDetail>(watchlistKeys.detail(watchlistId))?.items,
    ).toHaveLength(2);
  });
});

describe("buildReorderWatchlistItemsMutationOptions", () => {
  const watchlistId = "list-1";
  const items = [row("a", 0), row("b", 1), row("c", 2)];

  it("persists the optimistic order instead of applying the move twice", async () => {
    const twoItems = [row("a", 0), row("b", 1)];
    fetchReplies.push(reply(200, detail(watchlistId, [row("b", 0), row("a", 1)])));
    const client = createClient();
    client.setQueryData(watchlistKeys.detail(watchlistId), detail(watchlistId, twoItems));
    const options = buildReorderWatchlistItemsMutationOptions(client);

    const computed = await computeReorderVariables(client, watchlistId, "a", "down");
    expect(watchlistItemIds(computed!.items)).toEqual(["b", "a"]);
    await options.onMutate?.(computed!);
    await options.mutationFn(computed!);

    expect(fetchCalls).toEqual([
      {
        url: `/api/v1/watchlists/${watchlistId}/items/order`,
        method: "PUT",
        body: { item_ids: ["b", "a"] },
      },
    ]);
  });

  it("optimistically reorders and rolls back on error", async () => {
    const client = createClient();
    client.setQueryData(watchlistKeys.detail(watchlistId), detail(watchlistId, items));
    const options = buildReorderWatchlistItemsMutationOptions(client);

    const computed = await computeReorderVariables(client, watchlistId, "b", "up");
    const context = await options.onMutate?.(computed!);
    const optimistic = client.getQueryData<WatchlistDetail>(watchlistKeys.detail(watchlistId));
    expect(watchlistItemIds(optimistic!.items)).toEqual(["b", "a", "c"]);

    options.onError?.(new Error("boom"), computed!, context);
    expect(
      watchlistItemIds(
        client.getQueryData<WatchlistDetail>(watchlistKeys.detail(watchlistId))!.items,
      ),
    ).toEqual(["a", "b", "c"]);
  });

  it("boundary move sends nothing", async () => {
    const client = createClient();
    client.setQueryData(watchlistKeys.detail(watchlistId), detail(watchlistId, items));

    await expect(computeReorderVariables(client, watchlistId, "a", "up")).resolves.toBeNull();
    expect(fetchCalls).toEqual([]);
  });

  it("mutationFn is cache-independent", async () => {
    fetchReplies.push(reply(200, detail(watchlistId, [row("b", 0), row("a", 1)])));
    const client = createClient();
    client.setQueryData(
      watchlistKeys.detail(watchlistId),
      detail(watchlistId, [row("c", 0), row("b", 1), row("a", 2)]),
    );
    const options = buildReorderWatchlistItemsMutationOptions(client);

    await options.mutationFn({ watchlistId, items: [row("b", 0), row("a", 1)] });

    expect(fetchCalls).toEqual([
      {
        url: `/api/v1/watchlists/${watchlistId}/items/order`,
        method: "PUT",
        body: { item_ids: ["b", "a"] },
      },
    ]);
  });

  it("cache miss falls back to fetch", async () => {
    fetchReplies.push(reply(200, detail(watchlistId, [row("a", 0), row("b", 1)])));
    const client = createClient();

    const computed = await computeReorderVariables(client, watchlistId, "a", "down");
    expect(watchlistItemIds(computed!.items)).toEqual(["b", "a"]);
    expect(fetchCalls).toHaveLength(1);
  });

  it("failure propagates", async () => {
    fetchReplies.push(reply(500, { detail: "boom" }));
    const client = createClient();
    const options = buildReorderWatchlistItemsMutationOptions(client);

    await expect(
      options.mutationFn({ watchlistId, items: [row("b", 0), row("a", 1)] }),
    ).rejects.toMatchObject({ name: "ApiError", status: 500, detail: "boom" });
  });
});

describe("fetchWatchlistDetail", () => {
  it("loads a watchlist by id", async () => {
    fetchReplies.push(reply(200, detail("list-1", [])));
    await expect(fetchWatchlistDetail("list-1")).resolves.toEqual(detail("list-1", []));
    expect(fetchCalls).toEqual([
      { url: "/api/v1/watchlists/list-1", method: "GET", body: undefined },
    ]);
  });

  it("a missing watchlist shows the not-found state", async () => {
    // Regression: the old openapi-fetch client threw the bare body, which has
    // no status, so a 404 showed the generic error state instead.
    fetchReplies.push(reply(404, { detail: "Watchlist not found" }));
    const error = await fetchWatchlistDetail("gone").catch((e: unknown) => e);
    expect(error).toMatchObject({ name: "ApiError", status: 404 });
    expect(watchlistDetailViewState({ isPending: false, isError: true, error, itemCount: 0 })).toBe(
      "not-found",
    );
  });
});
