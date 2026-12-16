// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

const mocks = vi.hoisted(() => ({
  loading: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
  info: vi.fn(),
  warning: vi.fn(),
  dismiss: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    loading: mocks.loading,
    success: mocks.success,
    error: mocks.error,
    info: mocks.info,
    warning: mocks.warning,
    dismiss: mocks.dismiss,
  },
}));

vi.mock("@/hooks/use-event-stream", () => ({
  useEventStream: vi.fn(),
}));

import { useEventStream } from "@/hooks/use-event-stream";
import { useImportsQueue } from "@/hooks/use-imports-queue";
import { IMPORTS_SSE_COALESCE_MS } from "@/hooks/use-imports-queue-observation";
import type { ScanRunStatus } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { stubApiFetch } from "@/test-utils/api-fetch";
import type { ImportItem, ScanCandidate, ScanImport } from "@/lib/imports";

const IMPORTS = "GET /api/v1/imports";
const SCAN_STATUS = "GET /api/v1/imports/scan/status";
const COUNTS = "GET /api/v1/imports/counts";
const RESOLVE = "POST /api/v1/imports/resolve";

type IntervalQuery = { state: { data?: Record<string, unknown> } };

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function createClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
}

function wrapperFor(qc: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

function candidate(): ScanCandidate {
  return {
    media_type: "movie",
    media_id: "00000000-0000-0000-0000-000000000001",
    media_name: "Some Movie",
    media_year: null,
    confidence: 0.9,
    breakdown: null,
  };
}

function scanResultBase(id: string) {
  return {
    directory: `/lib/${id}`,
    detected_name: id,
    detected_year: null,
    media_type_hint: null,
    library_name: "lib",
    size_bytes: 0,
    file_count: 0,
    files: [],
    imported_name: null,
    imported_media_id: null,
    imported_media_type: null,
    import_error: null,
  };
}

function idleScanStatus(): ScanRunStatus {
  return { state: "idle", started_at: null, finished_at: null, items_found: 0, last_error: null };
}

function scanWithCandidate(id: string, dest: ScanCandidate): ScanImport {
  return {
    kind: "scan",
    id,
    result: {
      ...scanResultBase(id),
      status: "pending",
      candidates: [dest],
      provider_candidates: [],
    },
  };
}

function scanItem(id: string, status: "pending" | "queued" | "imported"): ImportItem {
  return {
    kind: "scan",
    id,
    result: {
      ...scanResultBase(id),
      status,
      candidates: [],
      provider_candidates: [],
    },
  };
}

function readInterval(qc: QueryClient, queryKey: readonly unknown[]) {
  const query = qc.getQueryCache().find({ queryKey });
  expect(query).toBeTruthy();
  const { refetchInterval } = query!.options;
  expect(typeof refetchInterval).toBe("function");
  return refetchInterval as (q: IntervalQuery) => number | false | undefined;
}

describe("useImportsQueue facade", () => {
  let api: ReturnType<typeof stubApiFetch>;
  let listItems: ImportItem[];
  let scanStatus: ScanRunStatus;
  let counts: {
    importing: number;
    import_total: number;
    review: number;
    retry: number;
    done: number;
    all: number;
  };

  beforeEach(() => {
    listItems = [];
    scanStatus = idleScanStatus();
    counts = { importing: 0, import_total: 0, review: 0, retry: 0, done: 0, all: 0 };
    api = stubApiFetch({
      [IMPORTS]: () => ({ body: { items: listItems, total: listItems.length } }),
      [SCAN_STATUS]: () => ({ body: scanStatus }),
      [COUNTS]: () => ({ body: counts }),
      [RESOLVE]: () => ({ body: { ok: true, detail: "" } }),
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("marks a scan queued before refetch and keeps the id when the row is off-page", async () => {
    const dest = candidate();
    const item = scanWithCandidate("s1", dest);
    listItems = [item];
    const qc = createClient();
    const { result } = renderHook(() => useImportsQueue(null, 1, 50), {
      wrapper: wrapperFor(qc),
    });

    await waitFor(() => expect(result.current.items).toEqual([item]));
    const getsBeforeAction = api.callsTo(IMPORTS).length;

    const post = deferred<{ body: { ok: boolean; detail: string } }>();
    api.routes[RESOLVE] = () => post.promise;

    act(() => {
      void result.current.pickScanCandidate(item, dest);
    });

    await waitFor(() => expect(result.current.queuedScanIds.has("s1")).toBe(true));
    expect(api.callsTo(IMPORTS)).toHaveLength(getsBeforeAction);

    listItems = [scanItem("other", "pending")];
    post.resolve({ body: { ok: true, detail: "" } });

    await waitFor(() => expect(result.current.items.map((row) => row.id)).toEqual(["other"]));
    expect(result.current.queuedScanIds.has("s1")).toBe(true);
  });

  it("refreshAll invalidates the imports query-key prefix", async () => {
    const qc = createClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const { result } = renderHook(() => useImportsQueue(null, 1, 50), {
      wrapper: wrapperFor(qc),
    });

    await waitFor(() => expect(result.current.scanState).toBe("idle"));
    invalidate.mockClear();

    act(() => {
      result.current.refreshAll();
    });

    expect(invalidate).toHaveBeenCalledWith({ queryKey: qk.imports.all });
  });

  it("polls scan status while running and counts while importing, and not when idle", async () => {
    const qc = createClient();
    renderHook(() => useImportsQueue(null, 1, 50), { wrapper: wrapperFor(qc) });

    await waitFor(() => {
      expect(qc.getQueryCache().find({ queryKey: [...qk.imports.scan(), "status"] })).toBeTruthy();
      expect(qc.getQueryCache().find({ queryKey: [...qk.imports.counts()] })).toBeTruthy();
    });

    const scanInterval = readInterval(qc, [...qk.imports.scan(), "status"]);
    expect(scanInterval({ state: { data: { state: "running" } } })).toEqual(expect.any(Number));
    expect(scanInterval({ state: { data: { state: "idle" } } })).toBe(false);

    const countsInterval = readInterval(qc, [...qk.imports.counts()]);
    expect(countsInterval({ state: { data: { importing: 2 } } })).toEqual(expect.any(Number));
    expect(countsInterval({ state: { data: { importing: 0 } } })).toBe(false);
  });
});

describe("active import search refresh", () => {
  const REVIEW_SEARCH = qk.imports.list("review", 1, 50, "beta");
  const DONE_SEARCH = qk.imports.list("done", 1, 50, "beta");
  const REVIEW_PAGE = qk.imports.list("review", 1, 50);
  let api: ReturnType<typeof stubApiFetch>;
  let qc: QueryClient;
  let reviewRows: ImportItem[];
  let doneRows: ImportItem[];

  beforeEach(() => {
    vi.useFakeTimers();
    vi.mocked(useEventStream).mockClear();
    reviewRows = [scanItem("review-mount", "pending")];
    doneRows = [scanItem("done-next", "imported")];
    api = stubApiFetch({
      [IMPORTS]: (call) => {
        const items = call.query.get("tab") === "done" ? doneRows : reviewRows;
        return { body: { items, total: items.length } };
      },
      [SCAN_STATUS]: () => ({ body: idleScanStatus() }),
      [COUNTS]: () => ({
        body: { importing: 0, import_total: 0, review: 0, retry: 0, done: 0, all: 0 },
      }),
    });
    qc = createClient();
    qc.setQueryData(REVIEW_PAGE, { items: [scanItem("page", "pending")], total: 1 });
    qc.setQueryData(REVIEW_SEARCH, { items: [scanItem("review-old", "pending")], total: 1 });
    qc.setQueryData(DONE_SEARCH, { items: [scanItem("done-old", "imported")], total: 1 });
    qc.setQueryData(qk.torrents.detail("tor-1"), { id: "tor-1" });
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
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

  function listCalls(tab: string) {
    return api.callsTo(IMPORTS).filter((call) => call.query.get("tab") === tab);
  }

  function ids(items: ImportItem[] | undefined) {
    return items?.map((row) => row.id);
  }

  function getsOf(key: string) {
    return api.callsTo(key).length;
  }

  it("refreshes the visible search page once for a burst and immediately for torrent.refresh", async () => {
    const { result } = renderHook(() => useImportsQueue("bucket:Review", 1, 50, " beta "), {
      wrapper: wrapperFor(qc),
    });
    // The global 60s staleTime must not apply: the mounted search page refetches.
    await flush(0);
    expect(ids(result.current.items)).toEqual(["review-mount"]);
    expect(listCalls("review").map((call) => Object.fromEntries(call.query))).toEqual([
      { tab: "review", offset: "0", limit: "50", q: "beta" },
    ]);
    const reviewQuery = qc.getQueryCache().find({ queryKey: REVIEW_SEARCH });
    expect((reviewQuery!.options as { refetchInterval?: unknown }).refetchInterval).toBeFalsy();

    reviewRows = [scanItem("review-next", "pending")];
    emit("import.updated", { torrent_id: "tor-1" });
    emit("import.updated", { torrent_id: "tor-1" });
    emit("torrent.updated", { id: "tor-2" });
    emit("torrent.updated", { id: "tor-2" });

    await flush(IMPORTS_SSE_COALESCE_MS - 1);
    expect(listCalls("review")).toHaveLength(1);
    expect(ids(result.current.items)).toEqual(["review-mount"]);

    await flush(1);
    // The query notification is a zero-delay timer queued at the debounce instant.
    await flush(1);
    expect(listCalls("review")).toHaveLength(2);
    expect(listCalls("done")).toHaveLength(0);
    expect(ids(result.current.items)).toEqual(["review-next"]);
    // Inactive pages are marked stale without fetching and keep their rows.
    expect(qc.getQueryState(DONE_SEARCH)?.isInvalidated).toBe(true);
    expect(ids(qc.getQueryData<{ items: ImportItem[] }>(DONE_SEARCH)?.items)).toEqual(["done-old"]);
    expect(qc.getQueryState(REVIEW_PAGE)?.isInvalidated).toBe(true);
    expect(ids(qc.getQueryData<{ items: ImportItem[] }>(REVIEW_PAGE)?.items)).toEqual(["page"]);
    // Mounted counts refetch with the list; scan status is untouched.
    expect(getsOf(COUNTS)).toBe(2);
    expect(getsOf(SCAN_STATUS)).toBe(1);
    expect(qc.getQueryData(qk.torrents.detail("tor-1"))).toEqual({ id: "tor-1" });
    expect(qc.getQueryState(qk.torrents.detail("tor-1"))?.isInvalidated).toBe(true);

    reviewRows = [scanItem("review-refresh", "queued")];
    emit("torrent.refresh", null);
    await flush(0);
    expect(listCalls("review")).toHaveLength(3);
    expect(ids(result.current.items)).toEqual(["review-refresh"]);

    await flush(IMPORTS_SSE_COALESCE_MS);
    expect(listCalls("review")).toHaveLength(3);
    expect(listCalls("done")).toHaveLength(0);
  });

  it("fetches an inactive tab's search page only after that tab is shown", async () => {
    const { result, rerender } = renderHook(
      ({ filter }: { filter: string }) => useImportsQueue(filter, 1, 50, "beta"),
      { wrapper: wrapperFor(qc), initialProps: { filter: "bucket:Review" } },
    );
    await flush(0);
    expect(listCalls("review")).toHaveLength(1);

    emit("import.updated", {});
    await flush(IMPORTS_SSE_COALESCE_MS);
    await flush(1);
    expect(listCalls("review")).toHaveLength(2);
    expect(listCalls("done")).toHaveLength(0);
    expect(qc.getQueryState(DONE_SEARCH)?.isInvalidated).toBe(true);

    rerender({ filter: "bucket:Done" });
    await flush(0);
    expect(listCalls("done")).toHaveLength(1);
    expect(listCalls("review")).toHaveLength(2);
    expect(ids(result.current.items)).toEqual(["done-next"]);
  });
});
