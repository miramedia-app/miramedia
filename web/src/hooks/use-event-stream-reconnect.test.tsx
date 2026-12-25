// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";

import { useImportsQueue } from "@/hooks/use-imports-queue";
import { useTorrentsList, useTorrentsSearchAll } from "@/hooks/use-torrents-list";
import { stubApiFetch } from "@/test-utils/api-fetch";

const IMPORTS = "GET /api/v1/imports";
const COUNTS = "GET /api/v1/imports/counts";
const SCAN_STATUS = "GET /api/v1/imports/scan/status";
const TORRENTS = "GET /api/v1/torrents";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() {}
}

function stream() {
  return FakeEventSource.instances.at(-1)!;
}

function emit(type: string, data: unknown = {}) {
  act(() => {
    for (const fn of stream().listeners.get(type) ?? []) {
      fn({ data: JSON.stringify(data) } as MessageEvent);
    }
  });
}

function serverAccepts() {
  act(() => stream().onopen?.());
  emit("ready");
}

async function wait(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** The server ends the stream; the hook connects again after its 1s delay. */
async function reconnect() {
  const before = FakeEventSource.instances.length;
  act(() => stream().onerror?.());
  await wait(1000);
  expect(FakeEventSource.instances).toHaveLength(before + 1);
  serverAccepts();
}

let qc: QueryClient;
let api: ReturnType<typeof stubApiFetch>;

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  vi.useFakeTimers();
  FakeEventSource.instances = [];
  api = stubApiFetch({
    [IMPORTS]: () => ({ body: { items: [], total: 0 } }),
    [COUNTS]: () => ({
      body: { importing: 0, import_total: 0, review: 0, retry: 0, done: 0, all: 0 },
    }),
    [SCAN_STATUS]: () => ({
      body: {
        state: "idle",
        started_at: null,
        finished_at: null,
        items_found: 0,
        last_error: null,
      },
    }),
    [TORRENTS]: () => ({ body: [] }),
  });
  vi.stubGlobal("EventSource", FakeEventSource);
  qc = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 60_000, refetchOnWindowFocus: false } },
  });
});

afterEach(() => {
  cleanup();
  qc.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("data after the event stream reconnects", () => {
  it("fetches the imports list and counts one time per reconnect", async () => {
    renderHook(() => useImportsQueue("bucket:Review", 1, 50), { wrapper });
    await wait(0);
    serverAccepts();
    await wait(1000);
    expect(api.callsTo(IMPORTS)).toHaveLength(1);
    expect(api.callsTo(COUNTS)).toHaveLength(1);

    await reconnect();
    // Events that arrive right after the reconnect share its refetch.
    emit("import.updated", { torrent_id: "tor-1" });
    emit("import.updated", { torrent_id: "tor-2" });
    await wait(1000);
    expect(api.callsTo(IMPORTS)).toHaveLength(2);
    expect(api.callsTo(COUNTS)).toHaveLength(2);

    await reconnect();
    await wait(1000);
    expect(api.callsTo(IMPORTS)).toHaveLength(3);
  });

  it("fetches the imports list when the first connection attempt fails", async () => {
    renderHook(() => useImportsQueue("bucket:Review", 1, 50), { wrapper });
    await wait(0);
    expect(api.callsTo(IMPORTS)).toHaveLength(1);

    await reconnect();
    await wait(1000);
    expect(api.callsTo(IMPORTS)).toHaveLength(2);
  });

  it("fetches the full torrents search list, which has no poll", async () => {
    renderHook(
      () => {
        useTorrentsList(1, 50);
        useTorrentsSearchAll(true);
      },
      { wrapper },
    );
    const searchCalls = () => api.callsTo(TORRENTS).filter((c) => c.query.get("live") === "false");
    await wait(0);
    serverAccepts();
    await wait(1000);
    expect(searchCalls()).toHaveLength(1);

    await reconnect();
    await wait(1000);
    expect(searchCalls()).toHaveLength(2);
  });
});
