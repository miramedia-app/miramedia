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

    const result = await fetchTorrentsPage(3, 50, { q: "one", status: [2, 3] });

    expect(api.calls).toHaveLength(1);
    expect(api.calls[0]!.path).toBe("/api/v1/torrents");
    const query = api.calls[0]!.query;
    expect(query.getAll("status")).toEqual(["2", "3"]);
    expect(Object.fromEntries(query)).toMatchObject({
      q: "one",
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

describe("list refresh", () => {
  let qc: QueryClient;
  let api: ReturnType<typeof stubApiFetch>;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(useEventStream).mockClear();
    api = stubApiFetch({
      [TORRENTS]: () => ({ body: [namedTorrent("a", "A")], headers: { "x-total-count": "1" } }),
    });
    qc = new QueryClient({
      defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
    });
    qc.setQueryData(qk.torrents.detail("tor-1"), { id: "tor-1" });
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.useRealTimers();
  });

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

  async function mount() {
    renderHook(() => useTorrentsList(1, 50, { q: "a" }), {
      wrapper: ({ children }: { children: ReactNode }) =>
        createElement(QueryClientProvider, { client: qc }, children),
    });
    await flush(0);
    expect(api.calls).toHaveLength(1);
  }

  it("reads the list one time after a burst of status events", async () => {
    await mount();
    emit("torrent.updated", { id: "tor-1" });
    emit("torrent.updated", { id: "tor-1" });
    emit("import.updated", { torrent_id: "tor-1" });

    await flush(TORRENT_LIST_COALESCE_MS - 1);
    expect(api.calls).toHaveLength(1);
    await flush(2);
    expect(api.calls).toHaveLength(2);
    expect(qc.getQueryState(qk.torrents.detail("tor-1"))?.isInvalidated).toBe(true);
  });

  it.each(["torrent.created", "torrent.refresh"] as const)(
    "%s reads the list now",
    async (type) => {
      await mount();
      emit(type);
      await flush(0);
      expect(api.calls).toHaveLength(2);
      expect(qc.getQueryState(qk.torrents.detail("tor-1"))?.isInvalidated).toBe(false);
    },
  );

  it("torrent.deleted removes the cached detail", async () => {
    await mount();
    emit("torrent.deleted", { id: "tor-1" });
    expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toBeUndefined();
    await flush(0);
    expect(api.calls).toHaveLength(2);
  });
});
