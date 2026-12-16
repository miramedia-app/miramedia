import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const mocks = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    error: mocks.error,
    success: mocks.success,
  },
}));

import {
  WATCHED_CACHE_KEYS,
  applyOptimisticWatched,
  buildSetWatchedMutationOptions,
  clearViewingActivity,
  invalidateWatchedCaches,
  invalidateWatchedItem,
  setSeasonWatched,
  setShowWatched,
  setWatchedState,
  showUnwatchedNeedsConfirmation,
  watchedQueryKey,
} from "@/hooks/use-watched-state";
import { ApiError } from "@/lib/api/fetch";
import type { WatchState } from "@/lib/api/gen/models";
import { stubApiFetch } from "@/test-utils/api-fetch";

function baseState(overrides: Partial<WatchState> = {}): WatchState {
  return {
    media_kind: "movie",
    media_id: "movie-1",
    watched: false,
    source: null,
    watched_at: null,
    play_count: 0,
    ...overrides,
  };
}

function createClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

describe("watchedQueryKey", () => {
  it("scopes watched queries by media kind and id", () => {
    expect(watchedQueryKey("episode", "ep-1")).toEqual(["playback", "watched", "episode", "ep-1"]);
  });
});

describe("applyOptimisticWatched", () => {
  it("keeps play history when unwatching and establishes a first play when watching", () => {
    const variables = { media_kind: "movie" as const, media_id: "movie-1" };
    expect(applyOptimisticWatched(baseState({ play_count: 3 }), false, variables).play_count).toBe(
      3,
    );
    expect(applyOptimisticWatched(baseState(), true, variables).play_count).toBe(1);
    expect(applyOptimisticWatched(baseState({ play_count: 3 }), true, variables).play_count).toBe(
      3,
    );
  });
  it("toggles watched while preserving identifiers", () => {
    const next = applyOptimisticWatched(baseState(), true, {
      media_kind: "movie",
      media_id: "movie-1",
    });
    expect(next).toMatchObject({
      media_kind: "movie",
      media_id: "movie-1",
      watched: true,
      source: "manual",
    });
  });
});

describe("buildSetWatchedMutationOptions", () => {
  const body = { media_kind: "movie" as const, media_id: "movie-1", watched: true };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("optimistically toggles watched before the API responds", async () => {
    const queryClient = createClient();
    const key = watchedQueryKey("movie", "movie-1");
    queryClient.setQueryData(key, baseState());

    const options = buildSetWatchedMutationOptions(queryClient);
    const context = await options.onMutate!(body);

    expect(queryClient.getQueryData<WatchState>(key)?.watched).toBe(true);
    expect(context).toEqual({ previous: baseState(), key });
  });

  it("rolls back on API error and shows an error toast", async () => {
    const queryClient = createClient();
    const key = watchedQueryKey("movie", "movie-1");
    const previous = baseState();
    queryClient.setQueryData(key, { ...previous, watched: true });

    const options = buildSetWatchedMutationOptions(queryClient);
    options.onError!(new Error("boom"), body, { previous, key });

    expect(queryClient.getQueryData<WatchState>(key)).toEqual(previous);
    expect(mocks.error).toHaveBeenCalledWith("Failed to update watched status");
  });

  it("shows success toast and invalidates the item plus aggregates on settle", async () => {
    const queryClient = createClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    const options = buildSetWatchedMutationOptions(queryClient);
    options.onSuccess!(baseState({ watched: true }), body);
    await options.onSettled!(baseState({ watched: true }), null, body, undefined);

    expect(mocks.success).toHaveBeenCalledWith("Marked as watched");
    const keys = invalidateSpy.mock.calls.map((c) => c[0]?.queryKey);
    expect(keys).toEqual([
      ["playback", "watched", "movie", "movie-1"],
      ["playback", "watch-next"],
      ["playback", "continue"],
      ["watchlists"],
    ]);
    expect(keys).not.toContainEqual(["playback", "watched"]);
  });
});

describe("invalidateWatchedCaches", () => {
  it("invalidates watched, watch-next, continue, and watchlists", async () => {
    const queryClient = createClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    await invalidateWatchedCaches(queryClient);

    expect(invalidateSpy).toHaveBeenCalledTimes(WATCHED_CACHE_KEYS.length);
    expect(invalidateSpy.mock.calls.map((c) => c[0]?.queryKey)).toEqual([...WATCHED_CACHE_KEYS]);
  });
});

describe("invalidateWatchedItem", () => {
  it("invalidates the per-item key and aggregates but not the bare watched prefix", async () => {
    const queryClient = createClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");

    await invalidateWatchedItem(queryClient, "episode", "ep-1");

    const keys = invalidateSpy.mock.calls.map((c) => c[0]?.queryKey);
    expect(keys).toEqual([
      ["playback", "watched", "episode", "ep-1"],
      ["playback", "watch-next"],
      ["playback", "continue"],
      ["watchlists"],
    ]);
    expect(keys).not.toContainEqual(["playback", "watched"]);
  });
});

describe("playback watched API calls", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("PUTs watch state updates", async () => {
    const state = baseState({ watched: true });
    const api = stubApiFetch({ "PUT /api/v1/playback/watched": () => ({ body: state }) });

    await expect(
      setWatchedState({ media_kind: "movie", media_id: "movie-1", watched: true }),
    ).resolves.toEqual(state);
    expect(api.calls[0]?.body).toEqual({ media_kind: "movie", media_id: "movie-1", watched: true });
  });

  it("throws ApiError when the API returns an error", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubApiFetch({
      "PUT /api/v1/playback/watched": () => ({ status: 404, body: { detail: "Movie not found" } }),
    });
    const error = await setWatchedState({
      media_kind: "movie",
      media_id: "movie-1",
      watched: false,
    }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, detail: "Movie not found" });
  });

  it("marks a season watched without specials", async () => {
    const api = stubApiFetch({ "PUT /api/v1/playback/watched/season": () => ({ status: 204 }) });
    await setSeasonWatched({ show_id: "show-1", season_number: 2, watched: true });
    expect(api.calls[0]?.body).toEqual({
      show_id: "show-1",
      season_number: 2,
      watched: true,
      include_specials: false,
    });
  });

  it("marks a show unwatched without specials", async () => {
    const api = stubApiFetch({ "PUT /api/v1/playback/watched/show": () => ({ status: 204 }) });
    await setShowWatched({ show_id: "show-1", watched: false });
    expect(api.calls[0]?.body).toEqual({
      show_id: "show-1",
      watched: false,
      include_specials: false,
    });
  });

  it("DELETEs viewing state", async () => {
    const api = stubApiFetch({ "DELETE /api/v1/playback/viewing-state": () => ({ status: 204 }) });
    await expect(clearViewingActivity()).resolves.toBeUndefined();
    expect(api.callsTo("DELETE /api/v1/playback/viewing-state")).toHaveLength(1);
  });

  it("rejects a failed season update so the mutation shows its error", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubApiFetch({ "PUT /api/v1/playback/watched/season": () => ({ status: 500 }) });
    await expect(
      setSeasonWatched({ show_id: "show-1", season_number: 2, watched: true }),
    ).rejects.toBeInstanceOf(ApiError);
  });
});

describe("showUnwatchedNeedsConfirmation", () => {
  it("requires confirmation only when multiple episodes would be affected", () => {
    expect(showUnwatchedNeedsConfirmation(true, 5)).toBe(false);
    expect(showUnwatchedNeedsConfirmation(false, 1)).toBe(false);
    expect(showUnwatchedNeedsConfirmation(false, 2)).toBe(true);
  });
});
