// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import { createElement, type ReactNode } from "react";

vi.mock("@/hooks/use-event-stream", () => ({
  useEventStream: vi.fn(),
}));

import { useEventStream } from "@/hooks/use-event-stream";
import {
  fetchTorrentsPage,
  torrentsListRefetchInterval,
  useTorrentsList,
  useTorrentsSearchAll,
  type RichTorrent,
} from "@/hooks/use-torrents-list";
import { qk } from "@/lib/query-keys";
import { stubApiFetch } from "@/test-utils/api-fetch";

const TORRENTS = "GET /api/v1/torrents";

afterEach(() => {
  vi.unstubAllGlobals();
});

const TORRENT_LIST_COALESCE_MS = 250;

describe("fetchTorrentsPage", () => {
  it("requests a single page with limit/offset, live:true, and reads X-Total-Count", async () => {
    const items = [{ id: "a", title: "One" }];
    const api = stubApiFetch({
      [TORRENTS]: () => ({ body: items, headers: { "x-total-count": "123" } }),
    });

    const result = await fetchTorrentsPage(3, 50);

    expect(api.calls).toHaveLength(1);
    expect(api.calls[0]!.path).toBe("/api/v1/torrents");
    expect(Object.fromEntries(api.calls[0]!.query)).toEqual({
      limit: "50",
      offset: "100",
      live: "true",
    });
    expect(result).toEqual({ items, total: 123 });
  });

  it("treats a missing X-Total-Count as unknown", async () => {
    const items = [
      { id: "a", title: "One" },
      { id: "b", title: "Two" },
    ];
    stubApiFetch({ [TORRENTS]: () => ({ body: items }) });

    const result = await fetchTorrentsPage(1, 50);

    expect(result.total).toBeNull();
    expect(result.items).toEqual(items);
  });

  it("treats a malformed X-Total-Count as unknown", async () => {
    const items = [{ id: "a", title: "One" }];
    stubApiFetch({ [TORRENTS]: () => ({ body: items, headers: { "x-total-count": "abc" } }) });

    const result = await fetchTorrentsPage(1, 50);

    expect(result.total).toBeNull();
    expect(result.items).toEqual(items);
  });
});

function torrent(status: RichTorrent["status"]): RichTorrent {
  return { status, progress: 0, num_peers: 0, num_seeds: 0, download_speed: 0 } as RichTorrent;
}

describe("torrentsListRefetchInterval", () => {
  it("polls every 5s while a torrent on the page is downloading", () => {
    expect(
      torrentsListRefetchInterval({
        items: [torrent(1), torrent(2)],
        total: 2,
      }),
    ).toBe(5000);
  });

  it("falls back to 60s when nothing on the page is downloading", () => {
    expect(torrentsListRefetchInterval({ items: [torrent(1), torrent(3)], total: 2 })).toBe(60000);
    expect(torrentsListRefetchInterval({ items: [], total: 0 })).toBe(60000);
    expect(torrentsListRefetchInterval(undefined)).toBe(60000);
  });
});

function namedTorrent(id: string, title: string): RichTorrent {
  return { ...torrent(3), id, title, hash: id };
}

describe("active torrent search refresh", () => {
  let qc: QueryClient;
  let pageRows: RichTorrent[];
  let dbRows: RichTorrent[];
  let api: ReturnType<typeof stubApiFetch>;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(useEventStream).mockClear();
    pageRows = [namedTorrent("page", "Page title")];
    dbRows = [namedTorrent("db-next", "Next title")];
    api = stubApiFetch({
      [TORRENTS]: (call) => {
        const items = call.query.get("live") === "false" ? dbRows : pageRows;
        return { body: items, headers: { "x-total-count": String(items.length) } };
      },
    });
    qc = new QueryClient({
      defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
    });
    qc.setQueryData(qk.torrents.list(1, 50), {
      items: [namedTorrent("page-old", "Old page")],
      total: 1,
    });
    qc.setQueryData(qk.torrents.searchAll(), [namedTorrent("db-old", "Old title")]);
    qc.setQueryData(qk.torrents.detail("tor-1"), { id: "tor-1" });
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.useRealTimers();
  });

  function wrapper({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client: qc }, children);
  }

  function useProbe(searchEnabled: boolean) {
    const list = useTorrentsList(1, 50);
    const search = useTorrentsSearchAll(searchEnabled);
    return { list, search };
  }

  function emit(type: string, data: unknown = null) {
    const handler = vi.mocked(useEventStream).mock.lastCall?.[0].handlers[type];
    if (!handler) throw new Error(`missing handler ${type}`);
    act(() => {
      handler(data, type);
    });
  }

  async function flush(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  function gets(live: boolean) {
    return api.calls.filter((call) => call.query.get("live") === String(live)).length;
  }

  function ids(items: { id?: string }[] | undefined) {
    return items?.map((row) => row.id);
  }

  async function mount(searchEnabled: boolean) {
    const rendered = renderHook(({ enabled }: { enabled: boolean }) => useProbe(enabled), {
      wrapper,
      initialProps: { enabled: searchEnabled },
    });
    await flush(0);
    expect(gets(false)).toBe(0);
    expect(gets(true)).toBeGreaterThan(0);
    return rendered;
  }

  it("refreshes active DB search once after a burst of status events", async () => {
    const { result } = await mount(true);
    const pageBaseline = gets(true);
    expect(ids(result.current.search.data)).toEqual(["db-old"]);
    const searchQuery = qc.getQueryCache().find({ queryKey: qk.torrents.searchAll() });
    const { refetchInterval } = searchQuery!.options as { refetchInterval?: unknown };
    expect(refetchInterval).toBeFalsy();

    emit("torrent.updated", { id: "tor-1" });
    emit("torrent.updated", { id: "tor-1" });
    emit("import.updated", { torrent_id: "tor-1" });
    emit("import.updated", { torrent_id: "tor-1" });

    await flush(TORRENT_LIST_COALESCE_MS - 1);
    expect(gets(false)).toBe(0);
    expect(ids(result.current.search.data)).toEqual(["db-old"]);

    await flush(1);
    // The query notification is a zero-delay timer queued at the debounce instant.
    await flush(1);
    expect(gets(false)).toBe(1);
    expect(gets(true)).toBe(pageBaseline + 1);
    expect(ids(result.current.search.data)).toEqual(["db-next"]);
    expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toEqual({ id: "tor-1" });
    expect(qc.getQueryState(qk.torrents.detail("tor-1"))?.isInvalidated).toBe(true);

    const searchCall = api.calls.find((call) => call.query.get("live") === "false");
    expect(searchCall?.path).toBe("/api/v1/torrents");
    expect(searchCall?.signal).toEqual(expect.any(AbortSignal));
    expect(Object.fromEntries(searchCall!.query)).toEqual({ live: "false" });
  });

  it.each(["torrent.created", "torrent.refresh"] as const)(
    "%s refreshes active DB search immediately and leaves detail cached",
    async (type) => {
      const { result } = await mount(true);
      const pageBaseline = gets(true);

      emit(type, null);
      await flush(0);

      expect(gets(false)).toBe(1);
      expect(gets(true)).toBe(pageBaseline + 1);
      expect(ids(result.current.search.data)).toEqual(["db-next"]);
      expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toEqual({ id: "tor-1" });
      expect(qc.getQueryState(qk.torrents.detail("tor-1"))?.isInvalidated).toBe(false);

      await flush(TORRENT_LIST_COALESCE_MS);
      expect(gets(false)).toBe(1);
    },
  );

  it("torrent.deleted removes the detail cache and refreshes active DB search", async () => {
    const { result } = await mount(true);
    const pageBaseline = gets(true);

    emit("torrent.deleted", { id: "tor-1" });
    expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toBeUndefined();

    await flush(0);
    expect(gets(false)).toBe(1);
    expect(gets(true)).toBe(pageBaseline + 1);
    expect(ids(result.current.search.data)).toEqual(["db-next"]);
    expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toBeUndefined();
  });

  it("marks an inactive search stale and fetches it on the next enable", async () => {
    const { result, rerender } = await mount(false);
    const pageBaseline = gets(true);
    expect(ids(result.current.search.data)).toEqual(["db-old"]);

    emit("torrent.updated", { id: "tor-1" });
    await flush(TORRENT_LIST_COALESCE_MS);
    expect(gets(false)).toBe(0);
    expect(gets(true)).toBe(pageBaseline + 1);
    expect(ids(result.current.search.data)).toEqual(["db-old"]);
    const inactive = qc.getQueryCache().find({ queryKey: qk.torrents.searchAll() });
    expect(inactive?.state.isInvalidated).toBe(true);
    expect(inactive?.isStaleByTime(10_000)).toBe(true);

    rerender({ enabled: true });
    await flush(0);
    expect(gets(false)).toBe(1);
    expect(ids(result.current.search.data)).toEqual(["db-next"]);
  });
});
