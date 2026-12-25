// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import type { EncodePreviewHeader, PreflightItem } from "@/lib/api/gen/models";

type Header = EncodePreviewHeader;
type PreviewItem = PreflightItem;

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

import { PreviewStoreUnavailableError, useEncodePreview } from "@/hooks/use-encode-preview";

let api: ReturnType<typeof stubApiFetch>;

type Reply = ApiReply;
type Handlers = {
  list?: () => Reply | Promise<Reply>;
  detail?: (id: string) => Reply | Promise<Reply>;
  items?: (id: string, offset: number, limit: number) => Reply | Promise<Reply>;
  create?: () => Reply | Promise<Reply>;
  cancel?: (id: string) => Reply | Promise<Reply>;
};

const MISSING: Reply = { status: 404, body: { detail: "missing" } };

let handlers: Handlers = {};

// One dispatcher serves every route; ids in the path make exact keys impractical.
function dispatch(call: { method: string; path: string; query: URLSearchParams }) {
  const parts = call.path.replace("/api/v1/encode/previews", "").split("/").filter(Boolean);
  const [id, tail] = parts;
  if (call.method === "GET" && parts.length === 0) return handlers.list?.() ?? MISSING;
  if (call.method === "POST" && parts.length === 0) return handlers.create?.() ?? MISSING;
  if (call.method === "GET" && id && !tail) return handlers.detail?.(id) ?? MISSING;
  if (call.method === "GET" && id && tail === "items") {
    const offset = Number(call.query.get("offset") ?? 0);
    const limit = Number(call.query.get("limit") ?? 50);
    return handlers.items?.(id, offset, limit) ?? MISSING;
  }
  if (call.method === "POST" && id && tail === "cancel") return handlers.cancel?.(id) ?? MISSING;
  return MISSING;
}

function route(next: Handlers) {
  handlers = next;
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

function header(overrides: Partial<Header> = {}): Header {
  const now = new Date().toISOString();
  return {
    preview_id: "00000000-0000-0000-0000-000000000101",
    owner_user_id: "00000000-0000-0000-0000-000000000001",
    kind: null,
    limit_files: 2000,
    time_budget_seconds: 1800,
    created_at: now,
    queued_at: now,
    started_at: null,
    finished_at: null,
    retain_until: null,
    expired_at: null,
    policy: null,
    wrapper_status: "queued",
    engine_status: null,
    cancel_state: "none",
    terminal: false,
    processed_count: 0,
    counts: {
      matches: 0,
      skipped_hdr: 0,
      would_encode: 0,
      probe_failed: 0,
      source_missing: 0,
    },
    counts_complete: false,
    truncated: false,
    truncation_reason: null,
    caveats: [],
    failure_reason: null,
    failure_class: null,
    schema_version: 1,
    ...overrides,
  };
}

function mockRoutes(active: Header, extra: Pick<Handlers, "create" | "cancel"> = {}) {
  route({
    ...extra,
    list: () => ok({ items: [active], total: 1, offset: 0, limit: 20 }),
    detail: (id) => (id === active.preview_id ? ok(active) : MISSING),
    items: () => ok({ preview_id: active.preview_id, items: [], total: 0, offset: 0, limit: 50 }),
  });
}
const REPORT_A = "00000000-0000-0000-0000-000000000101";
const REPORT_B = "00000000-0000-0000-0000-000000000102";
const FILE_PARTIAL = "00000000-0000-0000-0000-000000000201";
const FILE_FINAL = "00000000-0000-0000-0000-000000000202";
const FILE_OTHER = "00000000-0000-0000-0000-000000000203";
const FILE_LOOP = "00000000-0000-0000-0000-000000000204";

type HeldItems = {
  previewId: string;
  offset: number;
  limit: number;
  terminalAtStart: boolean;
  resolve: (fileIds: string[], total?: number) => void;
};
type PreviewTransport = {
  headers: Header[];
  held: HeldItems[];
  holdIds: Set<string>;
  afterFinal: boolean;
  catalog?: Map<string, string[]>;
  itemsHttpStatus?: number;
  listStatus?: number;
};

function previewItem(fileId: string): PreviewItem {
  return {
    kind: "movie",
    file_id: fileId,
    disposition: "would_encode",
    mismatch_reason: null,
    source_size_bytes: null,
    hardlink_count: null,
    embedded_subtitles: null,
    probed: null,
    track_changes: null,
    error_class: null,
    caveats: [],
  };
}

function itemsPage(
  previewId: string,
  fileIds: string[],
  offset = 0,
  total = fileIds.length,
  limit = 50,
) {
  return {
    preview_id: previewId,
    items: fileIds.map(previewItem),
    total,
    offset,
    limit,
  };
}

function fileId(n: number): string {
  return `00000000-0000-0000-0000-${n.toString(16).padStart(12, "0")}`;
}

function fileIds(count: number, start = 1): string[] {
  return Array.from({ length: count }, (_, index) => fileId(start + index));
}

function ok<T>(body: T): Reply {
  return { status: 200, body };
}

function copyHeader(row: Header): Header {
  return { ...row, counts: { ...row.counts }, caveats: [...row.caveats] };
}

function runningHeader(id = REPORT_A): Header {
  return header({
    preview_id: id,
    wrapper_status: "running",
    started_at: "2026-10-16T11:00:00.000Z",
    processed_count: 1,
  });
}

function finishedHeader(
  engine: "completed" | "cancelled",
  overrides: Partial<Header> = {},
): Header {
  return header({
    preview_id: REPORT_A,
    wrapper_status: null,
    engine_status: engine,
    terminal: true,
    counts_complete: true,
    cancel_state: engine === "cancelled" ? "terminal" : "none",
    finished_at: "2026-10-16T12:00:00.000Z",
    processed_count: 2,
    ...overrides,
  });
}

function transportState(headers: Header[]): PreviewTransport {
  return { headers, held: [], holdIds: new Set([REPORT_A]), afterFinal: false };
}

function installPreviewTransport(state: PreviewTransport) {
  route({
    list: () => {
      if (state.listStatus !== undefined && state.listStatus >= 400) {
        return { status: state.listStatus, body: { detail: "unavailable" } };
      }
      return ok({
        items: state.headers.map(copyHeader),
        total: state.headers.length,
        offset: 0,
        limit: 20,
      });
    },
    detail: (id) => {
      const row = state.headers.find((entry) => entry.preview_id === id);
      return row ? ok(copyHeader(row)) : MISSING;
    },
    items: async (id, offset, limit) => {
      if (state.itemsHttpStatus !== undefined && state.itemsHttpStatus >= 400) {
        return { status: state.itemsHttpStatus, body: { detail: "failed" } };
      }
      const row = state.headers.find((entry) => entry.preview_id === id);
      const terminalAtStart = Boolean(row?.terminal);
      if (state.holdIds.has(id)) {
        return await new Promise<Reply>((resolve) => {
          state.held.push({
            previewId: id,
            offset,
            limit,
            terminalAtStart,
            resolve: (rowIds, total) => {
              resolve(ok(itemsPage(id, rowIds, offset, total ?? rowIds.length, limit)));
            },
          });
        });
      }
      const catalogIds = state.catalog?.get(id);
      if (catalogIds) {
        return ok(
          itemsPage(id, catalogIds.slice(offset, offset + limit), offset, catalogIds.length, limit),
        );
      }
      if (id === REPORT_B) return ok(itemsPage(id, [FILE_OTHER], offset));
      if (!terminalAtStart) return ok(itemsPage(id, [FILE_PARTIAL], offset));
      if (state.afterFinal) return ok(itemsPage(id, [FILE_LOOP], offset));
      return ok(itemsPage(id, [FILE_PARTIAL, FILE_FINAL], offset));
    },
  });
}

async function flushTimers(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function flushUntil(ready: () => boolean, label: string) {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (ready()) return;
    await flushTimers(0);
  }
  throw new Error(`Timed out: ${label}`);
}

function mountStoredReport(options: {
  rows: string[];
  header?: Header;
  itemsHttpStatus?: number;
  others?: { id: string; rows: string[] }[];
}) {
  const qc = createClient();
  const primary =
    options.header ?? finishedHeader("completed", { processed_count: options.rows.length });
  const extras = (options.others ?? []).map((other) =>
    finishedHeader("completed", {
      preview_id: other.id,
      processed_count: other.rows.length,
    }),
  );
  const state = transportState([primary, ...extras]);
  state.holdIds = new Set();
  state.catalog = new Map<string, string[]>([
    [primary.preview_id, options.rows],
    ...(options.others ?? []).map((other) => [other.id, other.rows] as [string, string[]]),
  ]);
  if (options.itemsHttpStatus !== undefined) state.itemsHttpStatus = options.itemsHttpStatus;
  installPreviewTransport(state);
  const hook = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
  return { result: hook.result, state, qc };
}

function listAttempts(): number {
  return api.callsTo("GET /api/v1/encode/previews").length;
}

function headerMarks(rows: Header[] | undefined) {
  return (rows ?? []).map((row) => ({
    id: row.preview_id,
    terminal: row.terminal,
    processed_count: row.processed_count,
    wrapper_status: row.wrapper_status,
    engine_status: row.engine_status,
  }));
}

function stoppedHeader(kind: "failed" | "expired"): Header {
  return header({
    preview_id: REPORT_A,
    wrapper_status: kind,
    engine_status: null,
    terminal: true,
    finished_at: "2026-10-16T12:00:00.000Z",
    expired_at: kind === "expired" ? "2026-10-16T12:05:00.000Z" : null,
    failure_reason: kind === "failed" ? "worker_error" : null,
    processed_count: 3,
  });
}

function mountRunningBeside(savedRows: string[] = [FILE_OTHER]) {
  vi.useFakeTimers();
  const qc = createClient();
  const saved = finishedHeader("completed", {
    preview_id: REPORT_B,
    processed_count: savedRows.length,
  });
  const state = transportState([runningHeader(), saved]);
  state.holdIds = new Set();
  state.catalog = new Map<string, string[]>([
    [REPORT_A, [FILE_PARTIAL]],
    [REPORT_B, savedRows],
  ]);
  installPreviewTransport(state);
  const hook = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
  return { result: hook.result, state };
}

async function selectReportB(result: { current: ReturnType<typeof useEncodePreview> }, page = 1) {
  await flushUntil(() => (result.current.list.data?.length ?? 0) >= 2, "two headers");
  act(() => {
    result.current.setSelectedId(REPORT_B);
  });
  await flushUntil(
    () =>
      result.current.resolvedId === REPORT_B &&
      result.current.preview.data?.preview_id === REPORT_B,
    "selected report B",
  );
  if (page > 1) {
    act(() => {
      result.current.setItemPage(page);
    });
    await flushUntil(
      () =>
        result.current.itemPage === page && result.current.items.data?.offset === (page - 1) * 50,
      "item page",
    );
  }
}

function releaseHeld(
  state: PreviewTransport,
  previewId: string,
  which: "final" | "stale",
  fileIds: string[],
) {
  for (const call of state.held) {
    if (call.previewId !== previewId) continue;
    if (which === "final" && call.terminalAtStart) call.resolve(fileIds);
    if (which === "stale" && !call.terminalAtStart) call.resolve(fileIds);
  }
}

async function expectBlockedTerminalFetch(engine: "completed" | "cancelled") {
  vi.useFakeTimers();
  const qc = createClient();
  const other = finishedHeader("completed", { preview_id: REPORT_B, processed_count: 4 });
  const state = transportState([runningHeader(), other]);
  state.holdIds = new Set([REPORT_A]);
  installPreviewTransport(state);
  const futureKey = ["encode", "preview", "items", REPORT_A, 50, 50] as const;
  const otherKey = ["encode", "preview", "items", REPORT_B, 0, 50] as const;
  qc.setQueryData(futureKey, itemsPage(REPORT_A, [FILE_PARTIAL], 50));
  qc.setQueryData(otherKey, itemsPage(REPORT_B, [FILE_OTHER]));

  const { result, rerender } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
  await flushUntil(
    () => result.current.preview.data?.wrapper_status === "running",
    "running header",
  );
  await flushUntil(
    () => state.held.some((call) => call.previewId === REPORT_A && !call.terminalAtStart),
    "open first item request",
  );
  expect(result.current.items.data).toBeUndefined();

  state.headers = [finishedHeader(engine), other];
  await flushTimers(5000);
  await flushUntil(
    () => state.held.some((call) => call.previewId === REPORT_A && call.terminalAtStart),
    "post-terminal item request",
  );
  expect(result.current.items.data).toBeUndefined();

  releaseHeld(state, REPORT_A, "final", [FILE_PARTIAL, FILE_FINAL]);
  await flushUntil(
    () =>
      result.current.items.data?.items.length === 2 && result.current.items.isFetching === false,
    "final items",
  );
  releaseHeld(state, REPORT_A, "stale", [FILE_PARTIAL]);
  await flushTimers(0);

  expect(result.current.preview.data?.engine_status).toBe(engine);
  expect(result.current.preview.data?.terminal).toBe(true);
  expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([
    FILE_PARTIAL,
    FILE_FINAL,
  ]);
  expect(result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.terminal).toBe(true);
  expect(
    result.current.list.data?.find((row) => row.preview_id === REPORT_B)?.processed_count,
  ).toBe(4);
  expect(qc.getQueryState(futureKey)?.isInvalidated).toBe(true);
  expect(qc.getQueryState(otherKey)?.isInvalidated).toBe(false);

  state.holdIds = new Set();
  state.afterFinal = true;
  rerender();
  await flushTimers(15000);
  expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([
    FILE_PARTIAL,
    FILE_FINAL,
  ]);
}

describe("useEncodePreview", () => {
  beforeEach(() => {
    handlers = {};
    api = stubApiFetch(new Proxy({}, { get: () => dispatch }));
    vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("acknowledges cancel without marking terminal", async () => {
    const qc = createClient();
    const running = header({
      wrapper_status: "running",
      started_at: new Date().toISOString(),
      cancel_state: "none",
    });
    mockRoutes(running);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.preview.data?.wrapper_status).toBe("running"));

    const acknowledged = { ...running, cancel_state: "acknowledged" as const };
    mockRoutes(acknowledged, { cancel: () => ({ status: 202, body: acknowledged }) });

    await act(async () => {
      await result.current.cancel.mutateAsync(running.preview_id);
    });

    await waitFor(() => expect(result.current.preview.data?.cancel_state).toBe("acknowledged"));
    expect(result.current.preview.data?.terminal).toBe(false);
  });

  it("transitions to terminal cancelled when poll returns engine status", async () => {
    const qc = createClient();
    const running = header({
      wrapper_status: "running",
      started_at: new Date().toISOString(),
      cancel_state: "acknowledged",
    });
    const done = header({
      wrapper_status: null,
      engine_status: "cancelled",
      terminal: true,
      counts_complete: true,
      cancel_state: "terminal",
      finished_at: new Date().toISOString(),
    });
    mockRoutes(running);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.preview.data?.cancel_state).toBe("acknowledged"));

    mockRoutes(done);
    await act(async () => {
      await result.current.list.refetch();
      await result.current.preview.refetch();
    });
    await waitFor(() => expect(result.current.preview.data?.engine_status).toBe("cancelled"));
    expect(result.current.preview.data?.terminal).toBe(true);
    expect(result.current.hasKnownActive).toBe(false);
  });

  it("enables launch when detail is terminal but list still shows running", async () => {
    const qc = createClient();
    const staleRunning = header({
      wrapper_status: "running",
      started_at: new Date().toISOString(),
    });
    const terminal = header({
      wrapper_status: null,
      engine_status: "completed",
      terminal: true,
      counts_complete: true,
      finished_at: new Date().toISOString(),
    });
    route({
      list: () => ok({ items: [staleRunning], total: 1, offset: 0, limit: 20 }),
      detail: () => ok(terminal),
    });

    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.preview.data?.terminal).toBe(true));
    expect(result.current.hasKnownActive).toBe(false);
  });

  it("clears stale header data on 503", async () => {
    const qc = createClient();
    const active = header({ wrapper_status: "running", started_at: new Date().toISOString() });
    mockRoutes(active);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.preview.data?.wrapper_status).toBe("running"));

    route({
      list: () => ({ status: 503, body: {} }),
      detail: () => ({ status: 503, body: {} }),
    });

    await act(async () => {
      await result.current.preview.refetch().catch(() => undefined);
    });

    expect(result.current.storageUnavailable).toBe(true);
    expect(result.current.preview.data).toBeUndefined();
  });

  it("recovers after transport failure", async () => {
    const qc = createClient();
    const active = header();
    let failed = false;
    route({
      list: () => {
        if (!failed) {
          failed = true;
          throw new Error("network");
        }
        return ok({ items: [active], total: 1, offset: 0, limit: 20 });
      },
      detail: () => ok(active),
    });

    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.list.isError).toBe(true));
    await act(async () => {
      await result.current.list.refetch();
    });
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
  });

  it("reloads saved reports on remount", async () => {
    const qc = createClient();
    const saved = header({
      wrapper_status: null,
      engine_status: "completed",
      terminal: true,
      counts_complete: true,
      finished_at: new Date().toISOString(),
    });
    mockRoutes(saved);

    const first = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(first.result.current.list.data?.length).toBe(1));
    first.unmount();

    const second = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() =>
      expect(second.result.current.preview.data?.engine_status).toBe("completed"),
    );
    expect(listAttempts()).toBeGreaterThanOrEqual(2);
  });

  it("replaces a partial item page when the header becomes completed", async () => {
    vi.useFakeTimers();
    const qc = createClient();
    const state = transportState([runningHeader()]);
    state.holdIds = new Set();
    installPreviewTransport(state);
    const { result, rerender } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });

    await flushUntil(
      () => result.current.items.data?.items.map((item) => item.file_id).join() === FILE_PARTIAL,
      "partial item page",
    );

    const terminal = finishedHeader("completed");
    state.headers = [terminal];
    act(() => {
      qc.setQueryData(["encode", "preview", "detail", REPORT_A], terminal);
    });
    await flushUntil(
      () =>
        result.current.preview.data?.terminal === true &&
        result.current.list.data?.[0]?.terminal === true &&
        result.current.items.data?.items.map((item) => item.file_id).join() ===
          `${FILE_PARTIAL},${FILE_FINAL}` &&
        result.current.items.isFetching === false,
      "final item page",
    );
    expect(result.current.list.data?.[0]?.engine_status).toBe("completed");

    state.afterFinal = true;
    rerender();
    await flushTimers(15000);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([
      FILE_PARTIAL,
      FILE_FINAL,
    ]);
  });

  it("uses a post-terminal item fetch when the first request is still open", async () => {
    await expectBlockedTerminalFetch("completed");
  });

  it("uses a post-terminal item fetch when a cancelled header wins the race", async () => {
    await expectBlockedTerminalFetch("cancelled");
  });

  it("loads stored items for a report that is already terminal", async () => {
    const qc = createClient();
    const saved = finishedHeader("completed");
    route({
      list: () => ok({ items: [saved], total: 1, offset: 0, limit: 20 }),
      detail: () => ok(saved),
      items: () => ok(itemsPage(REPORT_A, [FILE_PARTIAL, FILE_FINAL])),
    });

    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.items.data?.items).toHaveLength(2));
    expect(result.current.preview.data?.terminal).toBe(true);
    expect(result.current.storageUnavailable).toBe(false);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([
      FILE_PARTIAL,
      FILE_FINAL,
    ]);
  });

  it("keeps the selected report when its final item fetch is still pending", async () => {
    vi.useFakeTimers();
    const qc = createClient();
    const state = transportState([
      runningHeader(),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: 4 }),
    ]);
    installPreviewTransport(state);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });

    await flushUntil(() => result.current.resolvedId === REPORT_A, "active report");
    await flushUntil(
      () => state.held.some((call) => call.previewId === REPORT_A && !call.terminalAtStart),
      "open first item request",
    );

    state.headers = [
      finishedHeader("completed"),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: 4 }),
    ];
    await flushTimers(5000);
    await flushUntil(
      () => state.held.some((call) => call.previewId === REPORT_A && call.terminalAtStart),
      "pending final item request",
    );

    act(() => {
      result.current.setSelectedId(REPORT_B);
    });
    await flushUntil(
      () => result.current.items.data?.items[0]?.file_id === FILE_OTHER,
      "selected report items",
    );

    releaseHeld(state, REPORT_A, "final", [FILE_PARTIAL, FILE_FINAL]);
    releaseHeld(state, REPORT_A, "stale", [FILE_PARTIAL]);
    await flushTimers(0);

    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.preview.data?.preview_id).toBe(REPORT_B);
    expect(result.current.items.data?.preview_id).toBe(REPORT_B);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([FILE_OTHER]);
  });

  it("throws PreviewStoreUnavailableError for launch 503", async () => {
    const qc = createClient();
    mockRoutes(header(), { create: () => ({ status: 503, body: {} }) });
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.list.isSuccess).toBe(true));
    await expect(
      act(async () => {
        await result.current.launch.mutateAsync();
      }),
    ).rejects.toBeInstanceOf(PreviewStoreUnavailableError);
  });

  it("loads page 2 and a short final page for 0, 1, 50, 51, and 101 rows", async () => {
    for (const count of [0, 1, 50, 51, 101]) {
      cleanup();
      const rows = fileIds(count, 1);
      const { result } = mountStoredReport({ rows });
      await waitFor(() => expect(result.current.items.isSuccess).toBe(true));
      const pageCount = Math.max(1, Math.ceil(count / 50));
      expect(result.current.itemPage).toBe(1);
      expect(result.current.itemPageCount).toBe(pageCount);
      expect(result.current.items.data?.total).toBe(count);
      expect(result.current.items.data?.offset).toBe(0);
      expect(result.current.items.data?.limit).toBe(50);
      expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
        rows.slice(0, 50),
      );

      if (count > 50) {
        act(() => {
          result.current.setItemPage(2);
        });
        await waitFor(() => expect(result.current.items.data?.offset).toBe(50));
        expect(result.current.itemPage).toBe(2);
        expect(result.current.items.data?.limit).toBe(50);
        expect(result.current.items.data?.total).toBe(count);
        expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
          rows.slice(50, 100),
        );
      }

      act(() => {
        result.current.setItemPage(pageCount);
      });
      await waitFor(() => expect(result.current.items.data?.offset).toBe((pageCount - 1) * 50));
      expect(result.current.itemPage).toBe(pageCount);
      expect(result.current.itemPageCount).toBe(pageCount);
      expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
        rows.slice((pageCount - 1) * 50, pageCount * 50),
      );

      act(() => {
        result.current.setItemPage(pageCount + 5);
      });
      expect(result.current.itemPage).toBe(pageCount);
      act(() => {
        result.current.setItemPage(0);
      });
      expect(result.current.itemPage).toBe(1);
    }
  });

  it("starts at page 1 when the selected report changes", async () => {
    const rows = fileIds(51, 1);
    const { result } = mountStoredReport({
      rows,
      others: [{ id: REPORT_B, rows: [FILE_OTHER] }],
    });
    await waitFor(() => expect(result.current.items.data?.items).toHaveLength(50));
    act(() => {
      result.current.setItemPage(2);
    });
    await waitFor(() => expect(result.current.items.data?.offset).toBe(50));
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([rows[50]]);

    act(() => {
      result.current.setSelectedId(REPORT_B);
    });
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(1);
    await waitFor(() => expect(result.current.items.data?.preview_id).toBe(REPORT_B));
    expect(result.current.itemPage).toBe(1);
    expect(result.current.itemPageCount).toBe(1);
    expect(result.current.items.data?.offset).toBe(0);
    expect(result.current.items.data?.limit).toBe(50);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([FILE_OTHER]);
  });

  it("requests offset zero when a report changes during a page request", async () => {
    const { result, state } = mountStoredReport({
      rows: fileIds(60, 1),
      others: [{ id: REPORT_B, rows: [FILE_OTHER] }],
    });
    await waitFor(() => expect(result.current.items.data?.items).toHaveLength(50));
    expect(result.current.items.data?.offset).toBe(0);

    state.holdIds = new Set([REPORT_A, REPORT_B]);
    act(() => {
      result.current.setItemPage(2);
    });
    await waitFor(() =>
      expect(state.held.some((call) => call.previewId === REPORT_A && call.offset === 50)).toBe(
        true,
      ),
    );
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data).toBeUndefined();

    act(() => {
      result.current.setSelectedId(REPORT_B);
    });
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data).toBeUndefined();
    await waitFor(() => expect(state.held.some((call) => call.previewId === REPORT_B)).toBe(true));
    const reportB = state.held.filter((call) => call.previewId === REPORT_B);
    expect(reportB.every((call) => call.offset === 0 && call.limit === 50)).toBe(true);

    const stale = state.held.find((call) => call.previewId === REPORT_A && call.offset === 50);
    if (!stale) throw new Error("missing page 2 request");
    await act(async () => {
      stale.resolve([fileId(9999)], 60);
    });
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data).toBeUndefined();

    await act(async () => {
      for (const call of state.held) {
        if (call.previewId === REPORT_B && call.offset === 0) call.resolve([FILE_OTHER], 1);
      }
    });
    await waitFor(() => expect(result.current.items.data?.preview_id).toBe(REPORT_B));
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data?.offset).toBe(0);
    expect(result.current.items.data?.limit).toBe(50);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([FILE_OTHER]);
  });

  it("refreshes page 2 when the report becomes terminal", async () => {
    vi.useFakeTimers();
    const qc = createClient();
    const partial = fileIds(60, 1);
    const finalRows = fileIds(60, 1000);
    const state = transportState([runningHeader()]);
    state.holdIds = new Set();
    state.catalog = new Map([[REPORT_A, partial]]);
    installPreviewTransport(state);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });

    await flushUntil(
      () => result.current.items.data?.items[0]?.file_id === partial[0],
      "partial page 1",
    );
    act(() => {
      result.current.setItemPage(2);
    });
    await flushUntil(
      () =>
        result.current.itemPage === 2 &&
        result.current.items.data?.offset === 50 &&
        result.current.items.data.items[0]?.file_id === partial[50],
      "partial page 2",
    );

    const terminal = finishedHeader("completed", { processed_count: 60 });
    state.headers = [terminal];
    state.catalog.set(REPORT_A, finalRows);
    act(() => {
      qc.setQueryData(["encode", "preview", "detail", REPORT_A], terminal);
    });
    await flushUntil(
      () =>
        result.current.itemPage === 2 &&
        result.current.preview.data?.terminal === true &&
        result.current.items.isFetching === false &&
        result.current.items.data?.offset === 50 &&
        result.current.items.data.items[0]?.file_id === finalRows[50],
      "terminal page 2",
    );
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
      finalRows.slice(50, 60),
    );
    expect(result.current.items.data?.limit).toBe(50);
    expect(result.current.items.data?.total).toBe(60);

    await flushTimers(15000);
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
      finalRows.slice(50, 60),
    );
  });

  it("clamps to the last stored page after a restart removes rows", async () => {
    const rows = fileIds(101, 1);
    const { result, state } = mountStoredReport({ rows });
    await waitFor(() => expect(result.current.items.data?.total).toBe(101));
    act(() => {
      result.current.setItemPage(3);
    });
    await waitFor(() => expect(result.current.items.data?.offset).toBe(100));
    expect(result.current.itemPage).toBe(3);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual([rows[100]]);

    const kept = fileIds(60, 1);
    state.catalog?.set(REPORT_A, kept);
    await act(async () => {
      await result.current.items.refetch();
    });
    await waitFor(() => {
      expect(result.current.itemPage).toBe(2);
      expect(result.current.items.data?.offset).toBe(50);
      expect(result.current.items.data?.total).toBe(60);
    });
    expect(result.current.itemPageCount).toBe(2);
    expect(result.current.items.data?.limit).toBe(50);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(
      kept.slice(50, 60),
    );

    await act(async () => {
      await result.current.items.refetch();
    });
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.offset).toBe(50);
    expect(result.current.items.data?.total).toBe(60);
  });

  it("clamps to page 1 when expiry removes every row", async () => {
    const { result, state } = mountStoredReport({ rows: fileIds(51, 1) });
    await waitFor(() => expect(result.current.items.data?.total).toBe(51));
    act(() => {
      result.current.setItemPage(2);
    });
    await waitFor(() => expect(result.current.items.data?.offset).toBe(50));
    expect(result.current.itemPage).toBe(2);

    state.catalog?.set(REPORT_A, []);
    await act(async () => {
      await result.current.items.refetch();
    });
    await waitFor(() => {
      expect(result.current.itemPage).toBe(1);
      expect(result.current.items.data?.offset).toBe(0);
      expect(result.current.items.data?.total).toBe(0);
    });
    expect(result.current.itemPageCount).toBe(1);
    expect(result.current.items.data?.items).toEqual([]);
    expect(result.current.items.data?.limit).toBe(50);
  });

  it("corrects again after a stale page total opens an empty page", async () => {
    const qc = new QueryClient({
      defaultOptions: {
        queries: { retry: false, refetchOnWindowFocus: false, staleTime: Infinity },
      },
    });
    const rows = fileIds(51, 1);
    const saved = finishedHeader("completed", { processed_count: rows.length });
    route({
      list: () => ok({ items: [saved], total: 1, offset: 0, limit: 20 }),
      detail: () => ok(saved),
      items: (_id, offset, limit) => {
        if (offset === 0)
          return ok(itemsPage(REPORT_A, rows.slice(0, limit), 0, rows.length, limit));
        return ok(itemsPage(REPORT_A, [], offset, 0, limit));
      },
    });

    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(result.current.items.data?.total).toBe(51));
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data?.offset).toBe(0);
    expect(result.current.items.data?.limit).toBe(50);

    act(() => {
      result.current.setItemPage(2);
    });
    await waitFor(() => {
      expect(result.current.itemPage).toBe(1);
      expect(result.current.items.data?.offset).toBe(0);
      expect(result.current.items.data?.total).toBe(51);
    });
    expect(result.current.itemPage).toBeLessThanOrEqual(result.current.itemPageCount);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(rows.slice(0, 50));

    act(() => {
      result.current.setItemPage(2);
    });
    await waitFor(() => {
      expect(result.current.itemPage).toBe(1);
      expect(result.current.items.data?.offset).toBe(0);
      expect(result.current.items.data?.total).toBe(51);
    });
    expect(result.current.itemPage).toBeLessThanOrEqual(result.current.itemPageCount);
    expect(result.current.items.data?.limit).toBe(50);
    expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(rows.slice(0, 50));

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 30));
    });
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data?.offset).toBe(0);
    expect(result.current.items.data?.total).toBe(51);
  });

  it("leaves item data unset after a transport error until retry succeeds", async () => {
    const rows = [fileId(1)];
    const { result, state } = mountStoredReport({ rows, itemsHttpStatus: 500 });
    await waitFor(() => expect(result.current.items.isError).toBe(true));
    expect(result.current.items.data).toBeUndefined();
    expect(result.current.storageUnavailable).toBe(false);
    expect(result.current.itemPage).toBe(1);
    expect(result.current.preview.data?.preview_id).toBe(REPORT_A);

    state.itemsHttpStatus = undefined;
    await act(async () => {
      await result.current.items.refetch();
    });
    await waitFor(() =>
      expect(result.current.items.data?.items.map((item) => item.file_id)).toEqual(rows),
    );
    expect(result.current.items.isError).toBe(false);
    expect(result.current.itemPage).toBe(1);
    expect(result.current.items.data?.offset).toBe(0);
    expect(result.current.items.data?.total).toBe(1);
    expect(result.current.items.data?.limit).toBe(50);
  });

  it("refreshes a running header while a completed report stays selected", async () => {
    const savedRows = fileIds(51, 1);
    const { result, state } = mountRunningBeside(savedRows);
    await selectReportB(result, 2);

    for (const row of result.current.list.data ?? []) {
      const source = state.headers.find((entry) => entry.preview_id === row.preview_id);
      expect(row).not.toBe(source);
    }
    state.headers[0].processed_count = 99;
    expect(result.current.list.data?.[0]?.processed_count).toBe(1);
    expect(result.current.hasKnownActive).toBe(true);

    state.headers = [
      finishedHeader("completed"),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: savedRows.length }),
    ];
    await flushTimers(5000);
    await flushUntil(() => result.current.hasKnownActive === false, "no active header");
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.offset).toBe(50);
    expect(result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.terminal).toBe(
      true,
    );

    const frozen = headerMarks(result.current.list.data);
    state.headers = [
      finishedHeader("completed", { processed_count: 77 }),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: 88 }),
    ];
    await flushTimers(15000);
    expect(headerMarks(result.current.list.data)).toEqual(frozen);
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);
  });

  it.each(["failed", "expired"] as const)(
    "keeps report B selected when report A becomes %s and then stops list refresh",
    async (kind) => {
      const { result, state } = mountRunningBeside();
      await selectReportB(result);
      state.headers[0].processed_count = 15;
      expect(result.current.list.data?.[0]?.processed_count).toBe(1);

      state.headers = [
        stoppedHeader(kind),
        finishedHeader("completed", { preview_id: REPORT_B, processed_count: 4 }),
      ];
      await flushTimers(5000);
      await flushUntil(
        () =>
          result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.wrapper_status ===
          kind,
        `${kind} header`,
      );
      expect(result.current.hasKnownActive).toBe(false);
      expect(result.current.resolvedId).toBe(REPORT_B);
      expect(result.current.itemPage).toBe(1);

      const frozen = headerMarks(result.current.list.data);
      state.headers = [
        stoppedHeader(kind),
        finishedHeader("completed", { preview_id: REPORT_B, processed_count: 9 }),
      ];
      state.headers[0].processed_count = 50;
      await flushTimers(15000);
      expect(headerMarks(result.current.list.data)).toEqual(frozen);
      expect(result.current.resolvedId).toBe(REPORT_B);
    },
  );

  it("refreshes the selected active report and keeps the item page", async () => {
    vi.useFakeTimers();
    const rows = fileIds(60, 1);
    const qc = createClient();
    const state = transportState([runningHeader()]);
    state.holdIds = new Set();
    state.catalog = new Map([[REPORT_A, rows]]);
    installPreviewTransport(state);
    const { result } = renderHook(() => useEncodePreview(), { wrapper: wrapperFor(qc) });

    await flushUntil(
      () =>
        result.current.resolvedId === REPORT_A &&
        result.current.items.data?.items[0]?.file_id === rows[0],
      "active page 1",
    );
    act(() => {
      result.current.setItemPage(2);
    });
    await flushUntil(
      () => result.current.itemPage === 2 && result.current.items.data?.offset === 50,
      "active page 2",
    );

    const before = listAttempts();
    state.headers = [runningHeader()];
    state.headers[0].processed_count = 40;
    await flushTimers(5000);
    await flushUntil(
      () => result.current.list.data?.[0]?.processed_count === 40,
      "refreshed active header",
    );
    expect(listAttempts()).toBeGreaterThan(before);
    expect(result.current.resolvedId).toBe(REPORT_A);
    expect(result.current.hasKnownActive).toBe(true);
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.offset).toBe(50);
    expect(result.current.items.data?.items[0]?.file_id).toBe(rows[50]);
  });

  it("stops list polling after 503 and resumes only while a header is active", async () => {
    const savedRows = fileIds(51, 1);
    const { result, state } = mountRunningBeside(savedRows);
    await selectReportB(result, 2);

    state.listStatus = 503;
    await flushTimers(5000);
    await flushUntil(() => result.current.storageUnavailable === true, "storage unavailable");
    expect(result.current.preview.data).toBeUndefined();
    expect(result.current.hasKnownActive).toBe(false);
    expect(result.current.list.data?.some((row) => row.terminal === false)).toBe(true);
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);

    const callsAfter503 = listAttempts();
    await flushTimers(5000);
    await flushTimers(5000);
    await flushTimers(5000);
    expect(listAttempts()).toBe(callsAfter503);
    expect(result.current.storageUnavailable).toBe(true);
    expect(result.current.preview.data).toBeUndefined();

    state.listStatus = undefined;
    state.headers = [
      runningHeader(),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: savedRows.length }),
    ];
    state.headers[0].processed_count = 8;
    await act(async () => {
      await result.current.list.refetch();
    });
    await flushUntil(() => result.current.storageUnavailable === false, "storage available");
    expect(
      result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.processed_count,
    ).toBe(8);
    expect(result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.terminal).toBe(
      false,
    );
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);
    expect(result.current.preview.data?.preview_id).toBe(REPORT_B);
    expect(result.current.hasKnownActive).toBe(true);

    const callsAfterRecover = listAttempts();
    state.headers = [
      runningHeader(),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: savedRows.length }),
    ];
    state.headers[0].processed_count = 11;
    await flushTimers(5000);
    await flushUntil(
      () =>
        result.current.list.data?.find((row) => row.preview_id === REPORT_A)?.processed_count ===
        11,
      "polling resumed",
    );
    expect(listAttempts()).toBeGreaterThan(callsAfterRecover);
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);

    state.headers = [
      finishedHeader("completed", { processed_count: 2 }),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: savedRows.length }),
    ];
    await flushTimers(5000);
    await flushUntil(() => result.current.hasKnownActive === false, "work finished");
    const frozen = headerMarks(result.current.list.data);
    const callsAfterTerminal = listAttempts();
    state.headers = [
      finishedHeader("completed", { processed_count: 99 }),
      finishedHeader("completed", { preview_id: REPORT_B, processed_count: 77 }),
    ];
    await flushTimers(15000);
    expect(headerMarks(result.current.list.data)).toEqual(frozen);
    expect(listAttempts()).toBe(callsAfterTerminal);
    expect(result.current.resolvedId).toBe(REPORT_B);
    expect(result.current.itemPage).toBe(2);
    expect(result.current.items.data?.offset).toBe(50);
  });
});
