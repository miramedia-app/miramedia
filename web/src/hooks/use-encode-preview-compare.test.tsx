// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from "@testing-library/react";
import type { ReactNode } from "react";
import {
  compareStoredPreviewReports,
  previewReportSelectable,
  type ComparePreviewHeader,
  type ComparePreviewItem,
} from "@/lib/encode-preview-compare";
import {
  EncodePreviewCompare,
  formatStoredCompareValue,
} from "@/components/encode/encode-preview-compare";
import { formatPreviewInstant } from "@/components/encode/encode-preview-decision-details";

import { stubApiFetch, type ApiCall, type ApiReply } from "@/test-utils/api-fetch";

import {
  encodePreviewCompareQueryKey,
  useEncodePreviewCompare,
} from "@/hooks/use-encode-preview-compare";

const EARLY = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const LATE = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const MOVIE_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const MOVIE_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";
const ACTIVE = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee";
const LIST_PATH = "/api/v1/encode/previews";

let api: ReturnType<typeof stubApiFetch>;

function stubRoutes(handler: (call: ApiCall) => ApiReply | Promise<ApiReply>) {
  api = stubApiFetch(new Proxy({}, { get: () => handler }));
}

function ok(body: unknown): ApiReply {
  return { status: 200, body };
}

function parsePath(path: string) {
  const m = path.match(/^\/api\/v1\/encode\/previews(?:\/([^/]+)(\/items)?)?$/);
  return { matched: m !== null, previewId: m?.[1], items: Boolean(m?.[2]) };
}

function policy() {
  return {
    target_video_codec: "h264",
    target_audio_codec: "aac",
    target_container: "mp4",
    max_height: 1080,
    reencode_hdr: false,
    max_concurrent: 1,
    window_start: "",
    window_end: "",
    scan_interval_hours: 24,
    replace_only_if_smaller: false,
    crf: 20,
    preset: "medium",
  };
}

function finished(previewId: string, startedAt: string): ComparePreviewHeader {
  return {
    preview_id: previewId,
    owner_user_id: "11111111-1111-4111-8111-111111111111",
    kind: null,
    limit_files: 2000,
    time_budget_seconds: 1800,
    created_at: startedAt,
    queued_at: startedAt,
    started_at: startedAt,
    finished_at: startedAt,
    retain_until: null,
    expired_at: null,
    policy: policy(),
    wrapper_status: null,
    engine_status: "completed",
    cancel_state: "none",
    terminal: true,
    processed_count: 1,
    counts: { matches: 1, skipped_hdr: 0, would_encode: 0, probe_failed: 0, source_missing: 0 },
    counts_complete: true,
    truncated: false,
    truncation_reason: null,
    caveats: [],
    failure_reason: null,
    failure_class: null,
    schema_version: 1,
  };
}

function running(previewId: string, startedAt: string): ComparePreviewHeader {
  return {
    ...finished(previewId, startedAt),
    finished_at: null,
    wrapper_status: "running",
    engine_status: null,
    terminal: false,
  };
}

function movie(fileId: string): ComparePreviewItem {
  return {
    kind: "movie",
    file_id: fileId,
    disposition: "matches",
    mismatch_reason: null,
    source_size_bytes: 100,
    hardlink_count: 1,
    embedded_subtitles: 0,
    probed: {
      video_codec: "h264",
      audio_codec: "aac",
      container: "mp4",
      height: 720,
      hdr: false,
      source: "mediainfo",
    },
    track_changes: null,
    caveats: [],
    error_class: null,
  };
}

const early = finished(EARLY, "2026-10-16T12:00:01Z");
const late = finished(LATE, "2026-10-16T13:00:01Z");

function installRoutes(options?: { block?: () => boolean }) {
  stubRoutes(async (call) => {
    if (options?.block?.()) {
      await new Promise<void>((resolve, reject) => {
        const abort = () => reject(new DOMException("aborted", "AbortError"));
        if (call.signal?.aborted) {
          abort();
          return;
        }
        call.signal?.addEventListener("abort", abort, { once: true });
      });
    }
    const { matched, previewId, items } = parsePath(call.path);
    if (matched && !previewId) {
      return ok({ items: [early, late], total: 2, offset: 0, limit: 20 });
    }
    if (matched && previewId && !items) return ok(previewId === EARLY ? early : late);
    if (matched && previewId && items) {
      const fileId = previewId === EARLY ? MOVIE_A : MOVIE_B;
      return ok({
        preview_id: previewId,
        items: [movie(fileId)],
        total: 1,
        offset: Number(call.query.get("offset") ?? 0),
        limit: Number(call.query.get("limit") ?? 200),
      });
    }
    return { status: 404, body: { detail: "SECRET_BODY" } };
  });
}

type SavedServer = {
  headers: ComparePreviewHeader[];
  listStatus: number;
  total: number | null;
  holdList: Promise<void> | null;
  paths: string[];
};

function savedServer(headers: ComparePreviewHeader[]): SavedServer {
  return { headers, listStatus: 200, total: null, holdList: null, paths: [] };
}

// Mutable API fixture with the real bounded list-page shape.
function installSavedServer(server: SavedServer) {
  stubRoutes(async (call) => {
    server.paths.push(call.path);
    const { matched, previewId, items } = parsePath(call.path);
    const missing = { status: 404, body: { detail: "missing" } };
    if (matched && !previewId) {
      if (server.holdList) await server.holdList;
      if (server.listStatus !== 200) {
        return { status: server.listStatus, body: { detail: "down" } };
      }
      const offset = Number(call.query.get("offset") ?? 0);
      const limit = Number(call.query.get("limit") ?? 20);
      return ok({
        items: server.headers.slice(offset, offset + limit),
        total: server.total ?? server.headers.length,
        offset,
        limit,
      });
    }
    const row = server.headers.find((entry) => entry.preview_id === previewId);
    if (!matched || !row) return missing;
    if (!items) return ok(row);
    return ok({
      preview_id: previewId,
      items: [movie(previewId === EARLY ? MOVIE_A : MOVIE_B)],
      total: 1,
      offset: Number(call.query.get("offset") ?? 0),
      limit: Number(call.query.get("limit") ?? 200),
    });
  });
}

function countPath(server: SavedServer, path: string) {
  return server.paths.filter((entry) => entry === path).length;
}

async function flushTimers(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function flushUntil(ready: () => boolean, label: string) {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (ready()) return;
    await flushTimers(1);
  }
  throw new Error(`Timed out: ${label}`);
}

function choice(
  result: { current: ReturnType<typeof useEncodePreviewCompare> },
  previewId: string,
) {
  return result.current.headers.find((row) => row.preview_id === previewId);
}

function choiceSelectable(
  result: { current: ReturnType<typeof useEncodePreviewCompare> },
  previewId: string,
) {
  const row = choice(result, previewId);
  return row != null && previewReportSelectable(row);
}

function reloadButton() {
  return screen.getByRole("button", { name: "Reload saved reports" }) as HTMLButtonElement;
}

function retryButton() {
  return screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
}

function reportInput(index: number) {
  const trigger = screen.getAllByRole("combobox")[index];
  const input = document.getElementById(`${trigger?.id}-hidden-input`);
  if (!(input instanceof HTMLInputElement)) throw new Error("Report input is missing");
  return input;
}

function optionName(row: ComparePreviewHeader, status: string) {
  return `${status} ${formatPreviewInstant(row.created_at)}`;
}

async function openReportOption(index: number, name: string) {
  const trigger = screen.getAllByRole("combobox")[index];
  if (!trigger) throw new Error("Report select is missing");
  fireEvent.mouseDown(trigger);
  return screen.findByRole("option", { name });
}

async function chooseReport(index: number, row: ComparePreviewHeader) {
  const option = await openReportOption(index, optionName(row, "Completed"));
  fireEvent.pointerDown(option, { pointerType: "mouse", button: 0 });
  fireEvent.click(option);
  await waitFor(() => expect(reportInput(index).value).toBe(row.preview_id));
}

const clients: QueryClient[] = [];

function createClient() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: 3, refetchOnWindowFocus: true } },
  });
  clients.push(qc);
  return qc;
}

function wrapperFor(qc: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

describe("useEncodePreviewCompare", () => {
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    for (const qc of clients.splice(0)) qc.clear();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("hides a success that cancellation restores, then retries on purpose", async () => {
    let block = false;
    installRoutes({ block: () => block });
    const qc = createClient();
    const { result } = renderHook(() => useEncodePreviewCompare(), { wrapper: wrapperFor(qc) });
    act(() => {
      result.current.setFirstId(EARLY);
      result.current.setSecondId(LATE);
    });
    await waitFor(() => expect(result.current.visible.phase).toBe("ready"));
    const ready = result.current.visible;
    if (ready.phase !== "ready") throw new Error("missing ready comparison");
    expect(ready.comparison.tallies?.stored_facts_equal).toBe(0);
    expect(ready.comparison.tallies?.observed_only_on_left).toBe(1);
    const key = result.current.queryKey;
    expect(key).toEqual(encodePreviewCompareQueryKey(LATE, EARLY));
    const query = qc.getQueryCache().find({ queryKey: key ?? [] });
    const options = query?.options as
      | {
          retry?: boolean | number;
          refetchOnWindowFocus?: boolean;
          refetchInterval?: false | number;
          placeholderData?: unknown;
        }
      | undefined;
    expect(options?.retry).toBe(false);
    expect(options?.refetchOnWindowFocus).toBe(false);
    expect(options?.refetchInterval).toBe(false);
    expect(options?.placeholderData).toBeUndefined();
    const callsBeforeRefetch = api.calls.length;

    block = true;
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.fetching).toBe(true));
    expect(result.current.visible.phase).toBe("loading");

    act(() => result.current.cancel());
    await waitFor(() => expect(result.current.visible.phase).toBe("cancelled"));
    const cancelled = result.current.visible;
    if (cancelled.phase !== "cancelled") throw new Error("cancel did not settle");
    expect(cancelled.comparison.outcome).toBe("incomplete");
    expect(cancelled.comparison.reason).toBe("cancelled");
    expect(cancelled.comparison.tallies).toBeNull();
    const restored = qc.getQueryData<
      Awaited<
        ReturnType<typeof import("@/lib/encode-preview-compare-load").loadStoredPreviewComparison>
      >
    >(key ?? []);
    expect(restored?.comparison.outcome).toBe("stored_rows_complete");
    expect(restored?.comparison.tallies).not.toBeNull();
    expect(JSON.stringify(cancelled.comparison)).not.toContain("SECRET_BODY");

    block = false;
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.visible.phase).toBe("ready"));
    expect(api.calls.length).toBeGreaterThan(callsBeforeRefetch);
    const retried = result.current.visible;
    if (retried.phase !== "ready") throw new Error("retry did not finish");
    expect(retried.comparison.tallies).not.toBeNull();
    expect(api.calls.every((call) => call.method === "GET")).toBe(true);
  });

  it("swaps orientation without a new request", async () => {
    installRoutes();
    const qc = createClient();
    const { result } = renderHook(() => useEncodePreviewCompare(), { wrapper: wrapperFor(qc) });
    act(() => {
      result.current.setFirstId(LATE);
      result.current.setSecondId(EARLY);
    });
    await waitFor(() => expect(result.current.visible.phase).toBe("ready"));
    const beforeSwap = result.current.visible;
    if (beforeSwap.phase !== "ready") throw new Error("missing ready comparison");
    expect(beforeSwap.comparison.rows.map((row) => [row.class, row.identity.file_id])).toEqual([
      ["observed_only_on_left", MOVIE_A],
      ["observed_only_on_right", MOVIE_B],
    ]);
    const calls = api.calls.length;
    act(() => result.current.swap());
    expect(api.calls.length).toBe(calls);
    const afterSwap = result.current.visible;
    expect(afterSwap.phase).toBe("ready");
    if (afterSwap.phase !== "ready") throw new Error("swap cleared the comparison");
    expect(afterSwap.comparison.rows.map((row) => [row.class, row.identity.file_id])).toEqual([
      ["observed_only_on_left", MOVIE_B],
      ["observed_only_on_right", MOVIE_A],
    ]);
    expect(result.current.fetching).toBe(false);
  });

  it("does not start a comparison when the saved-report list is incomplete", async () => {
    const modes = ["total-above-40", "changed-totals"] as const;
    for (const mode of modes) {
      cleanup();
      const paths: string[] = [];
      stubRoutes(async (call) => {
        paths.push(call.path);
        if (call.path !== "/api/v1/encode/previews") return { status: 500 };
        const offset = Number(call.query.get("offset") ?? 0);
        if (mode === "total-above-40") {
          return ok({ items: [early, late], total: 41, offset, limit: 20 });
        }
        return ok({
          items: [offset === 0 ? early : late],
          total: offset === 0 ? 25 : 26,
          offset,
          limit: 20,
        });
      });
      const qc = createClient();
      const { result, unmount } = renderHook(() => useEncodePreviewCompare(), {
        wrapper: wrapperFor(qc),
      });
      await waitFor(() => expect(result.current.listIncomplete).toBe(true));
      act(() => {
        result.current.setFirstId(EARLY);
        result.current.setSecondId(LATE);
      });
      await waitFor(() => expect(result.current.queryKey).not.toBeNull());
      expect(result.current.listAllowsCompare).toBe(false);
      const listCalls = paths.length;
      act(() => {
        result.current.retry();
      });
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      expect(paths).toHaveLength(listCalls);
      expect(paths.every((path) => path === "/api/v1/encode/previews")).toBe(true);
      expect(result.current.fetching).toBe(false);
      expect(result.current.visible.phase).toBe("idle");
      expect(result.current.queryKey).not.toBeNull();
      unmount();
    }
  });

  it("polls the saved list until a running report finishes, then stops", async () => {
    vi.useFakeTimers();
    const server = savedServer([running(ACTIVE, "2026-10-16T14:00:01Z"), early]);
    installSavedServer(server);
    const qc = createClient();
    const { result } = renderHook(() => useEncodePreviewCompare(), { wrapper: wrapperFor(qc) });
    await flushUntil(() => choice(result, ACTIVE) != null, "saved list");
    expect(choiceSelectable(result, ACTIVE)).toBe(false);

    server.headers = [finished(ACTIVE, "2026-10-16T14:00:01Z"), early];
    await flushTimers(5_000);
    await flushUntil(() => choiceSelectable(result, ACTIVE), "finished report selectable");

    const listCalls = countPath(server, LIST_PATH);
    await flushTimers(30_000);
    expect(countPath(server, LIST_PATH)).toBe(listCalls);
  });

  it("stops polling when the saved list fails or becomes incomplete", async () => {
    for (const mode of ["error", "incomplete"] as const) {
      cleanup();
      vi.useFakeTimers();
      const server = savedServer([running(ACTIVE, "2026-10-16T14:00:01Z"), early]);
      installSavedServer(server);
      const qc = createClient();
      const { result, unmount } = renderHook(() => useEncodePreviewCompare(), {
        wrapper: wrapperFor(qc),
      });
      await flushUntil(() => result.current.listAllowsCompare, `${mode}: saved list`);

      if (mode === "error") server.listStatus = 500;
      else server.total = 41;
      await flushTimers(5_000);
      await flushUntil(() => !result.current.listAllowsCompare, `${mode}: list blocked`);
      if (mode === "error") expect(result.current.listError).not.toBeNull();
      else expect(result.current.listIncomplete).toBe(true);

      // The fixture still reports an active row, so only the stop rule ends polling.
      const listCalls = countPath(server, LIST_PATH);
      await flushTimers(30_000);
      expect(countPath(server, LIST_PATH)).toBe(listCalls);
      unmount();
      vi.useRealTimers();
    }
  });

  it("keeps a ready comparison stable while list polling sees another report finish", async () => {
    vi.useFakeTimers();
    const server = savedServer([early, late, running(ACTIVE, "2026-10-16T14:00:01Z")]);
    installSavedServer(server);
    const qc = createClient();
    const phases: string[] = [];
    const { result } = renderHook(
      () => {
        const compare = useEncodePreviewCompare();
        phases.push(compare.visible.phase);
        return compare;
      },
      { wrapper: wrapperFor(qc) },
    );
    await flushUntil(() => result.current.listAllowsCompare, "saved list");
    act(() => {
      result.current.setFirstId(LATE);
      result.current.setSecondId(EARLY);
    });
    await flushUntil(() => result.current.visible.phase === "ready", "ready comparison");
    const ready = result.current.visible;
    if (ready.phase !== "ready") throw new Error("missing ready comparison");
    expect(ready.left?.preview_id).toBe(EARLY);
    const requestsBefore = server.paths.length;
    const listCallsBefore = countPath(server, LIST_PATH);
    phases.length = 0;

    server.headers = [early, late, finished(ACTIVE, "2026-10-16T14:00:01Z")];
    await flushTimers(5_000);
    await flushUntil(() => choiceSelectable(result, ACTIVE), "third report selectable");
    await flushTimers(0);

    expect(phases.length).toBeGreaterThan(0);
    expect(phases.every((phase) => phase === "ready")).toBe(true);
    expect(result.current.fetching).toBe(false);
    const after = result.current.visible;
    if (after.phase !== "ready") throw new Error("list refresh cleared the comparison");
    expect(after.comparison).toBe(ready.comparison);
    expect(after.left?.preview_id).toBe(EARLY);
    expect(after.right?.preview_id).toBe(LATE);
    // Only the bounded list request ran: no header or item reloads for the selected pair.
    expect(countPath(server, LIST_PATH)).toBe(listCallsBefore + 1);
    expect(server.paths.length).toBe(requestsBefore + 1);

    act(() => result.current.swap());
    const swapped = result.current.visible;
    if (swapped.phase !== "ready") throw new Error("swap cleared the comparison");
    expect(swapped.left?.preview_id).toBe(LATE);
    expect(server.paths.length).toBe(requestsBefore + 1);
  });

  it("reloads saved choices on demand when no report is active", async () => {
    const server = savedServer([early]);
    installSavedServer(server);
    const qc = createClient();
    render(<EncodePreviewCompare />, { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(reloadButton().disabled).toBe(false));
    expect(countPath(server, LIST_PATH)).toBe(1);

    server.headers = [early, late];
    let release = () => {};
    server.holdList = new Promise<void>((resolve) => {
      release = resolve;
    });
    fireEvent.click(reloadButton());
    await waitFor(() => expect(reloadButton().disabled).toBe(true));
    server.holdList = null;
    release();
    await waitFor(() => expect(reloadButton().disabled).toBe(false));

    const option = await openReportOption(0, optionName(late, "Completed"));
    expect(option.getAttribute("aria-disabled")).not.toBe("true");
  });

  it("keeps the selected pair through a failed reload and recovers on a deliberate reload", async () => {
    const server = savedServer([early, late]);
    installSavedServer(server);
    const qc = createClient();
    render(<EncodePreviewCompare />, { wrapper: wrapperFor(qc) });
    await waitFor(() => expect(reloadButton().disabled).toBe(false));
    await chooseReport(0, early);
    await chooseReport(1, late);
    await screen.findByText(/^Left report:/);
    expect(retryButton().disabled).toBe(false);

    server.listStatus = 500;
    fireEvent.click(reloadButton());
    await waitFor(() => expect(screen.queryByText(/^Left report:/)).toBeNull());
    await waitFor(() => expect(reloadButton().disabled).toBe(false));
    expect(retryButton().disabled).toBe(true);
    expect(reportInput(0).value).toBe(EARLY);
    expect(reportInput(1).value).toBe(LATE);

    server.listStatus = 200;
    fireEvent.click(reloadButton());
    await screen.findByText(/^Left report:/);
    expect(reportInput(0).value).toBe(EARLY);
    expect(reportInput(1).value).toBe(LATE);
    expect(retryButton().disabled).toBe(false);
  });

  it("formats a changed caveat list with labels and keeps unknown repeated tokens", () => {
    const leftItem = {
      ...movie(MOVIE_A),
      caveats: ["hardlink_not_detected", "audio_channels_unknown"],
    };
    const rightItem = {
      ...movie(MOVIE_A),
      caveats: ["not_a_known_caveat", "hardlink_not_detected", "hardlink_not_detected"],
    };
    const compared = compareStoredPreviewReports({
      itemsComplete: true,
      left: {
        header: finished(EARLY, "2026-10-16T12:00:01Z"),
        items: [leftItem],
        reportedTotal: 1,
      },
      right: {
        header: finished(LATE, "2026-10-16T13:00:01Z"),
        items: [rightItem],
        reportedTotal: 1,
      },
    });
    const diff = compared.rows[0]?.field_diffs.find((entry) => entry.path === "caveats");
    expect(diff).toBeDefined();
    if (!diff) throw new Error("missing caveat diff");
    expect(formatStoredCompareValue("caveats", diff.left)).toBe(
      "Audio channel layout is unknown., Hard links were not detected.",
    );
    expect(formatStoredCompareValue("caveats", diff.right)).toBe(
      "Hard links were not detected., Hard links were not detected., not_a_known_caveat",
    );
  });
});
