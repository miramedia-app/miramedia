import {
  COMPARE_LIMITS,
  blockedStoredComparison,
  changedReportComparison,
  compareStoredPreviewReports,
  headerConsistencyStamp,
  previewReportSelectable,
  previewStatusLabel,
  storedPreviewHeaderGate,
  type CompareOutcome,
  type ComparePreviewHeader,
  type ComparePreviewItem,
  type ComparePreviewSide,
  type CompareReason,
  type CompareTallies,
  type StoredPreviewComparison,
} from "@/lib/encode-preview-compare";

export type CompareListPage = {
  items: ComparePreviewHeader[];
  total: number;
  offset: number;
  limit: number;
};

export type CompareItemsPage = {
  preview_id: string;
  items: ComparePreviewItem[];
  total: number;
  offset: number;
  limit: number;
};

export type CompareTransportResponse<T> = {
  status: number;
  data?: T;
};

export type CompareTransport = {
  list: (args: {
    offset: number;
    limit: number;
    signal: AbortSignal;
  }) => Promise<CompareTransportResponse<CompareListPage>>;
  header: (args: {
    previewId: string;
    signal: AbortSignal;
  }) => Promise<CompareTransportResponse<ComparePreviewHeader>>;
  items: (args: {
    previewId: string;
    offset: number;
    limit: number;
    signal: AbortSignal;
  }) => Promise<CompareTransportResponse<CompareItemsPage>>;
};

export type CompareAttemptView = {
  outcome: CompareOutcome;
  reason: CompareReason;
  tallies: CompareTallies | null;
  bufferKept: boolean;
};

export type CompareLoadResult = {
  comparison: StoredPreviewComparison;
  attemptsStarted: number;
  retriesUsed: number;
  retryLimit: 1;
  thirdAttemptStarted: false;
  buffersDiscarded: number[];
  discardedBuffersUsedInResult: false;
  pureFunctionCalls: number;
  pureInputAttempt: number | null;
  pureInputRightMaxHeight: number | null;
  visibleAfterEachAttempt: CompareAttemptView[];
  requestCount: number;
  itemRequestCount: number;
  maxItemInFlight: number;
  kept: { left: ComparePreviewSide; right: ComparePreviewSide } | null;
};

export type CompareListResult = {
  headers: ComparePreviewHeader[];
  listIncomplete: boolean;
  error: StoredPreviewComparison | null;
  requestCount: number;
};

type CallResult<T> =
  | { type: "data"; status: number; data?: T }
  | { type: "aborted" }
  | { type: "over_budget" };

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

function failureFromStatus(status: number): StoredPreviewComparison {
  if (status === 503) return blockedStoredComparison("unavailable", "store_unavailable");
  if (status === 404) return blockedStoredComparison("unavailable", "report_not_visible");
  return blockedStoredComparison("unavailable", "validation_failed");
}

function viewOf(comparison: StoredPreviewComparison, bufferKept: boolean): CompareAttemptView {
  return {
    outcome: comparison.outcome,
    reason: comparison.reason,
    tallies: comparison.tallies,
    bufferKept,
  };
}

export async function loadComparePreviewList(
  transport: CompareTransport,
  signal: AbortSignal,
): Promise<CompareListResult> {
  let requestCount = 0;
  const take = async (offset: number): Promise<CallResult<CompareListPage>> => {
    if (signal.aborted) return { type: "aborted" };
    if (requestCount >= COMPARE_LIMITS.maxListPages) {
      return { type: "over_budget" };
    }
    requestCount += 1;
    try {
      const response = await transport.list({
        offset,
        limit: COMPARE_LIMITS.listLimit,
        signal,
      });
      if (signal.aborted) return { type: "aborted" };
      return { type: "data", status: response.status, data: response.data };
    } catch (error) {
      if (signal.aborted || isAbortError(error)) return { type: "aborted" };
      return { type: "data", status: 0 };
    }
  };

  const first = await take(0);
  if (first.type === "aborted") {
    return {
      headers: [],
      listIncomplete: false,
      error: blockedStoredComparison("incomplete", "cancelled"),
      requestCount,
    };
  }
  if (first.type === "over_budget") {
    return {
      headers: [],
      listIncomplete: true,
      error: blockedStoredComparison("unavailable", "over_budget"),
      requestCount,
    };
  }
  if (first.status !== 200 || !pageShapeOk(first.data, 0, COMPARE_LIMITS.listLimit)) {
    return {
      headers: [],
      listIncomplete: false,
      error: failureFromStatus(first.status),
      requestCount,
    };
  }
  const firstPage = first.data;
  let headers = [...firstPage.items];
  let listIncomplete = firstPage.total > COMPARE_LIMITS.listLimit * COMPARE_LIMITS.maxListPages;
  if (firstPage.total > COMPARE_LIMITS.listLimit) {
    const second = await take(COMPARE_LIMITS.listLimit);
    if (second.type === "aborted") {
      return {
        headers: [],
        listIncomplete: false,
        error: blockedStoredComparison("incomplete", "cancelled"),
        requestCount,
      };
    }
    if (second.type === "over_budget") {
      return {
        headers: headers.slice(0, COMPARE_LIMITS.listLimit * COMPARE_LIMITS.maxListPages),
        listIncomplete: true,
        error: null,
        requestCount,
      };
    }
    if (
      second.status !== 200 ||
      !pageShapeOk(second.data, COMPARE_LIMITS.listLimit, COMPARE_LIMITS.listLimit)
    ) {
      return {
        headers: [],
        listIncomplete: false,
        error: failureFromStatus(second.status),
        requestCount,
      };
    }
    if (second.data.total !== firstPage.total) listIncomplete = true;
    if (second.data.total > COMPARE_LIMITS.listLimit * COMPARE_LIMITS.maxListPages) {
      listIncomplete = true;
    }
    headers = headers.concat(second.data.items);
  }
  return {
    headers: headers.slice(0, COMPARE_LIMITS.listLimit * COMPARE_LIMITS.maxListPages),
    listIncomplete,
    error: null,
    requestCount,
  };
}

function plainRecord(value: unknown): value is { [key: string]: unknown } {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nullableText(value: unknown): boolean {
  return value === null || typeof value === "string";
}

function createdAtOk(value: unknown): value is string {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value))) return false;
  try {
    // Same call as formatPreviewInstant. An unusable instant must not reach the picker.
    const formatted = new Date(value).toLocaleString();
    return typeof formatted === "string" && formatted.length > 0;
  } catch {
    return false;
  }
}

function listHeaderOk(entry: unknown): entry is ComparePreviewHeader {
  if (!plainRecord(entry)) return false;
  const row = entry;
  if (typeof row.preview_id !== "string" || row.preview_id.length === 0) return false;
  if (!createdAtOk(row.created_at)) return false;
  if (!nullableText(row.wrapper_status) || !nullableText(row.engine_status)) return false;
  if (!nullableText(row.expired_at)) return false;
  if (!nullableText(row.failure_reason) || !nullableText(row.failure_class)) return false;
  if (typeof row.terminal !== "boolean" || typeof row.counts_complete !== "boolean") return false;
  if (typeof row.schema_version !== "number") return false;
  if (!(row.policy === null || plainRecord(row.policy))) return false;
  try {
    const header = entry as ComparePreviewHeader;
    previewStatusLabel(header);
    previewReportSelectable(header);
    return true;
  } catch {
    return false;
  }
}

function pageShapeOk(
  page: CompareListPage | undefined,
  offset: number,
  limit: number,
): page is CompareListPage {
  return (
    page !== undefined &&
    Array.isArray(page.items) &&
    page.items.every(listHeaderOk) &&
    page.items.length <= limit &&
    typeof page.total === "number" &&
    page.offset === offset &&
    page.limit === limit
  );
}

export async function loadStoredPreviewComparison(input: {
  transport: CompareTransport;
  leftId: string;
  rightId: string;
  signal: AbortSignal;
  fetchLimit?: number;
}): Promise<CompareLoadResult> {
  const fetchLimit = input.fetchLimit ?? COMPARE_LIMITS.itemFetchLimit;
  const trace = {
    attemptsStarted: 0,
    buffersDiscarded: [] as number[],
    pureFunctionCalls: 0,
    pureInputAttempt: null as number | null,
    pureInputRightMaxHeight: null as number | null,
    visibleAfterEachAttempt: [] as CompareAttemptView[],
    requestCount: 0,
    itemRequestCount: 0,
    maxItemInFlight: 0,
    itemInFlight: 0,
  };

  const finish = (
    comparison: StoredPreviewComparison,
    kept: CompareLoadResult["kept"],
  ): CompareLoadResult => ({
    comparison,
    attemptsStarted: trace.attemptsStarted,
    retriesUsed: Math.max(0, trace.attemptsStarted - 1),
    retryLimit: 1,
    thirdAttemptStarted: false,
    buffersDiscarded: trace.buffersDiscarded,
    discardedBuffersUsedInResult: false,
    pureFunctionCalls: trace.pureFunctionCalls,
    pureInputAttempt: trace.pureInputAttempt,
    pureInputRightMaxHeight: trace.pureInputRightMaxHeight,
    visibleAfterEachAttempt: trace.visibleAfterEachAttempt,
    requestCount: trace.requestCount,
    itemRequestCount: trace.itemRequestCount,
    maxItemInFlight: trace.maxItemInFlight,
    kept,
  });

  const call = async <T>(
    kind: "header" | "items",
    run: () => Promise<CompareTransportResponse<T>>,
  ): Promise<CallResult<T>> => {
    if (input.signal.aborted) return { type: "aborted" };
    if (trace.requestCount >= COMPARE_LIMITS.maxHttpCalls) return { type: "over_budget" };
    if (kind === "items") {
      if (trace.itemInFlight >= COMPARE_LIMITS.maxInFlightItemRequests) {
        return { type: "over_budget" };
      }
      trace.itemInFlight += 1;
      trace.maxItemInFlight = Math.max(trace.maxItemInFlight, trace.itemInFlight);
      trace.itemRequestCount += 1;
    }
    trace.requestCount += 1;
    try {
      const response = await run();
      if (input.signal.aborted) return { type: "aborted" };
      return { type: "data", status: response.status, data: response.data };
    } catch (error) {
      if (input.signal.aborted || isAbortError(error)) return { type: "aborted" };
      return { type: "data", status: 0 };
    } finally {
      if (kind === "items") trace.itemInFlight -= 1;
    }
  };

  const readHeader = async (
    previewId: string,
  ): Promise<
    { ok: true; header: ComparePreviewHeader } | { ok: false; comparison: StoredPreviewComparison }
  > => {
    const response = await call("header", () =>
      input.transport.header({ previewId, signal: input.signal }),
    );
    if (response.type === "aborted") {
      return { ok: false, comparison: blockedStoredComparison("incomplete", "cancelled") };
    }
    if (response.type === "over_budget") {
      return { ok: false, comparison: blockedStoredComparison("unavailable", "over_budget") };
    }
    if (response.status !== 200 || !isHeader(response.data)) {
      return { ok: false, comparison: failureFromStatus(response.status) };
    }
    return { ok: true, header: response.data };
  };

  const readPairHeaders = async (): Promise<
    | { ok: true; left: ComparePreviewHeader; right: ComparePreviewHeader }
    | { ok: false; comparison: StoredPreviewComparison }
  > => {
    const left = await readHeader(input.leftId);
    if (!left.ok) return left;
    const right = await readHeader(input.rightId);
    if (!right.ok) return right;
    return { ok: true, left: left.header, right: right.header };
  };

  const classifyTotalChange = async (previewId: string): Promise<StoredPreviewComparison> => {
    const next = await readHeader(previewId);
    if (!next.ok) return next.comparison;
    return changedReportComparison(next.header);
  };

  type SideCursor = {
    items: ComparePreviewItem[];
    offset: number;
    total: number | null;
    pages: number;
    done: boolean;
  };

  const readItems = async (): Promise<
    | { ok: true; left: SideCursor; right: SideCursor }
    | { ok: false; comparison: StoredPreviewComparison }
  > => {
    const left: SideCursor = { items: [], offset: 0, total: null, pages: 0, done: false };
    const right: SideCursor = { items: [], offset: 0, total: null, pages: 0, done: false };
    const step = async (
      previewId: string,
      cursor: SideCursor,
    ): Promise<StoredPreviewComparison | null> => {
      if (cursor.done) return null;
      if (cursor.total !== null && cursor.offset >= cursor.total) {
        cursor.done = true;
        return null;
      }
      if (cursor.pages >= COMPARE_LIMITS.maxItemPagesPerReport) {
        return blockedStoredComparison("unavailable", "over_budget");
      }
      const requestedOffset = cursor.offset;
      const response = await call("items", () =>
        input.transport.items({
          previewId,
          offset: requestedOffset,
          limit: fetchLimit,
          signal: input.signal,
        }),
      );
      if (response.type === "aborted") return blockedStoredComparison("incomplete", "cancelled");
      if (response.type === "over_budget") {
        return blockedStoredComparison("unavailable", "over_budget");
      }
      cursor.pages += 1;
      if (
        response.status !== 200 ||
        !isItemsPage(response.data, previewId, requestedOffset, fetchLimit)
      ) {
        return failureFromStatus(response.status === 200 ? 0 : response.status);
      }
      const page = response.data;
      if (page.total > COMPARE_LIMITS.maxItemsPerReport) {
        return blockedStoredComparison("unavailable", "over_budget");
      }
      if (cursor.total === null) cursor.total = page.total;
      else if (page.total !== cursor.total) return classifyTotalChange(previewId);
      if (page.items.length > fetchLimit || requestedOffset + page.items.length > page.total) {
        return blockedStoredComparison("unavailable", "page_mismatch");
      }
      cursor.items.push(...page.items);
      if (cursor.items.length > COMPARE_LIMITS.maxItemsPerReport) {
        return blockedStoredComparison("unavailable", "over_budget");
      }
      cursor.offset += fetchLimit;
      const shortPage = page.items.length < fetchLimit;
      const reachedEnd = cursor.offset >= page.total || shortPage;
      if (reachedEnd) {
        if (cursor.items.length !== page.total) {
          return blockedStoredComparison("unavailable", "page_mismatch");
        }
        cursor.done = true;
      }
      return null;
    };

    while (!left.done || !right.done) {
      const leftStop = await step(input.leftId, left);
      if (leftStop) return { ok: false, comparison: leftStop };
      const rightStop = await step(input.rightId, right);
      if (rightStop) return { ok: false, comparison: rightStop };
      if (left.done && right.done) break;
    }
    return { ok: true, left, right };
  };

  for (let attempt = 1; attempt <= COMPARE_LIMITS.maxAttempts; attempt += 1) {
    trace.attemptsStarted = attempt;
    const start = await readPairHeaders();
    if (!start.ok) {
      if (start.comparison.reason === "cancelled" || start.comparison.reason === "over_budget") {
        trace.buffersDiscarded.push(attempt);
      }
      return finish(start.comparison, null);
    }
    const startLeftStamp = headerConsistencyStamp(start.left);
    const startRightStamp = headerConsistencyStamp(start.right);
    const gated = storedPreviewHeaderGate(start.left, start.right);
    if (gated) return finish(gated, null);

    const pages = await readItems();
    if (!pages.ok) {
      trace.buffersDiscarded.push(attempt);
      return finish(pages.comparison, null);
    }
    const finals = await readPairHeaders();
    if (!finals.ok) {
      trace.buffersDiscarded.push(attempt);
      return finish(finals.comparison, null);
    }
    const stampsMatch =
      headerConsistencyStamp(finals.left) === startLeftStamp &&
      headerConsistencyStamp(finals.right) === startRightStamp;
    if (!stampsMatch) {
      trace.buffersDiscarded.push(attempt);
      if (attempt < COMPARE_LIMITS.maxAttempts) {
        trace.visibleAfterEachAttempt.push({
          outcome: "incomplete",
          reason: "report_changed_retrying",
          tallies: null,
          bufferKept: false,
        });
        continue;
      }
      const changed = blockedStoredComparison("unavailable", "report_changed");
      trace.visibleAfterEachAttempt.push(viewOf(changed, false));
      return finish(changed, null);
    }

    const leftSide: ComparePreviewSide = {
      header: finals.left,
      items: pages.left.items,
      reportedTotal: pages.left.total ?? pages.left.items.length,
    };
    const rightSide: ComparePreviewSide = {
      header: finals.right,
      items: pages.right.items,
      reportedTotal: pages.right.total ?? pages.right.items.length,
    };
    trace.pureFunctionCalls += 1;
    trace.pureInputAttempt = attempt;
    const rightPolicy = rightSide.header.policy;
    trace.pureInputRightMaxHeight =
      rightPolicy != null && typeof rightPolicy === "object" && "max_height" in rightPolicy
        ? numberOrNull(rightPolicy.max_height)
        : null;
    const comparison = compareStoredPreviewReports({
      itemsComplete: true,
      left: leftSide,
      right: rightSide,
    });
    trace.visibleAfterEachAttempt.push(viewOf(comparison, true));
    return finish(comparison, { left: leftSide, right: rightSide });
  }

  const changed = blockedStoredComparison("unavailable", "report_changed");
  return finish(changed, null);
}

function numberOrNull(value: unknown): number | null {
  return typeof value === "number" ? value : null;
}

function isHeader(value: ComparePreviewHeader | undefined): value is ComparePreviewHeader {
  return value !== undefined && typeof value.preview_id === "string";
}

function isItemsPage(
  page: CompareItemsPage | undefined,
  previewId: string,
  offset: number,
  limit: number,
): page is CompareItemsPage {
  return (
    page !== undefined &&
    page.preview_id === previewId &&
    page.offset === offset &&
    page.limit === limit &&
    Array.isArray(page.items) &&
    typeof page.total === "number"
  );
}
