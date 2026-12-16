"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import * as React from "react";
import { ApiError } from "@/lib/api/fetch";
import {
  getEncodePreview,
  listEncodePreviewItems,
  listEncodePreviews,
} from "@/lib/api/gen/endpoints/encode/encode";
import {
  blockedStoredComparison,
  compareStoredPreviewReports,
  orientStoredSides,
  type ComparePreviewHeader,
  type StoredPreviewComparison,
} from "@/lib/encode-preview-compare";
import {
  loadComparePreviewList,
  loadStoredPreviewComparison,
  type CompareListResult,
  type CompareLoadResult,
  type CompareTransport,
} from "@/lib/encode-preview-compare-load";

const listKey = ["encode", "preview", "compare", "list", "v1"] as const;
const LIST_POLL_MS = 5_000;

// Poll only a complete, successful list that still has active reports.
// v5 passes the query: https://tanstack.com/query/latest/docs/framework/react/guides/migrating-to-v5
function listRefetchInterval(data: CompareListResult | undefined): number | false {
  if (!data || data.error != null || data.listIncomplete) return false;
  return data.headers.some((row) => row.terminal === false) ? LIST_POLL_MS : false;
}

export function encodePreviewCompareQueryKey(previewIdA: string, previewIdB: string) {
  const [first, second] = [previewIdA, previewIdB].sort();
  return ["encode", "preview", "compare", "v1", first, second] as const;
}

async function asResult<T>(
  request: Promise<T>,
): Promise<{ status: 200; data: T } | { status: number }> {
  try {
    return { status: 200, data: await request };
  } catch (err) {
    if (err instanceof ApiError) return { status: err.status };
    throw err;
  }
}

function apiTransport(): CompareTransport {
  return {
    list: ({ offset, limit, signal }) =>
      asResult(listEncodePreviews({ offset, limit }, { signal })),
    header: ({ previewId, signal }) => asResult(getEncodePreview(previewId, { signal })),
    items: ({ previewId, offset, limit, signal }) =>
      asResult(listEncodePreviewItems(previewId, { offset, limit }, { signal })),
  };
}

export type CompareVisible =
  | { phase: "idle" | "loading" }
  | {
      phase: "ready" | "cancelled" | "error";
      comparison: StoredPreviewComparison;
      left: ComparePreviewHeader | null;
      right: ComparePreviewHeader | null;
    };

export function useEncodePreviewCompare() {
  const qc = useQueryClient();
  const [firstId, setFirstIdState] = React.useState<string | null>(null);
  const [secondId, setSecondIdState] = React.useState<string | null>(null);
  const [swapped, setSwapped] = React.useState(false);
  const [cancelledPair, setCancelledPair] = React.useState<string | null>(null);
  const pair = firstId && secondId ? [firstId, secondId].sort().join("\0") : "";
  const cancelled = pair !== "" && cancelledPair === pair;
  const queryKey =
    firstId && secondId && firstId !== secondId
      ? encodePreviewCompareQueryKey(firstId, secondId)
      : null;

  const list = useQuery<CompareListResult>({
    queryKey: listKey,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: (query) => listRefetchInterval(query.state.data),
    queryFn: ({ signal }) => loadComparePreviewList(apiTransport(), signal),
  });

  const listAllowsCompare =
    list.data != null && list.data.error == null && list.data.listIncomplete !== true;

  const comparison = useQuery({
    queryKey: queryKey ?? ["encode", "preview", "compare", "v1", "idle"],
    enabled: queryKey !== null && listAllowsCompare,
    retry: false,
    refetchOnWindowFocus: false,
    refetchInterval: false,
    queryFn: ({ signal }) => {
      if (!firstId || !secondId) {
        return Promise.reject(new Error("Choose two stored reports"));
      }
      return loadStoredPreviewComparison({
        transport: apiTransport(),
        leftId: firstId,
        rightId: secondId,
        signal,
      });
    },
  });

  const setFirstId = React.useCallback((id: string) => {
    setFirstIdState(id);
    setSecondIdState((current) => (current === id ? null : current));
  }, []);

  const setSecondId = React.useCallback((id: string) => {
    setSecondIdState(id);
    setFirstIdState((current) => (current === id ? null : current));
  }, []);

  const cancel = React.useCallback(() => {
    if (!queryKey) return;
    setCancelledPair(pair);
    // cancelQueries restores the previous cache. Hide that restored success.
    // https://tanstack.com/query/v5/docs/framework/react/guides/query-cancellation
    void qc.cancelQueries({ queryKey, exact: true });
  }, [pair, qc, queryKey]);

  const retry = React.useCallback(() => {
    if (!queryKey || !listAllowsCompare) return;
    setCancelledPair(null);
    void qc.refetchQueries({ queryKey, exact: true });
  }, [listAllowsCompare, qc, queryKey]);

  const swap = React.useCallback(() => {
    setSwapped((current) => !current);
  }, []);

  const data = comparison.data;
  const oriented = React.useMemo(() => {
    if (!data?.kept) return null;
    return orientStoredSides(data.kept.left, data.kept.right, swapped);
  }, [data, swapped]);
  const orientedComparison = React.useMemo(() => {
    if (!oriented) return null;
    return compareStoredPreviewReports({
      itemsComplete: true,
      left: oriented.left,
      right: oriented.right,
    });
  }, [oriented]);

  const visible = visibleComparison({
    listAllowsCompare,
    firstId,
    secondId,
    cancelled,
    fetching: comparison.fetchStatus === "fetching",
    pending: comparison.isPending,
    isError: comparison.isError,
    data,
    orientedComparison,
    left: oriented?.left.header ?? null,
    right: oriented?.right.header ?? null,
  });

  return {
    headers: (list.data?.headers ?? []).slice(0, 40),
    listIncomplete: list.data?.listIncomplete ?? false,
    listAllowsCompare,
    listError: list.data?.error ?? null,
    listLoading: list.isPending,
    listFetching: list.fetchStatus === "fetching",
    reloadList: () => {
      void list.refetch();
    },
    firstId,
    secondId,
    setFirstId,
    setSecondId,
    swap,
    canSwap: Boolean(data?.kept) && !cancelled && comparison.fetchStatus !== "fetching",
    cancel,
    retry,
    fetching: comparison.fetchStatus === "fetching",
    visible,
    queryKey,
  };
}

function visibleComparison(input: {
  listAllowsCompare: boolean;
  firstId: string | null;
  secondId: string | null;
  cancelled: boolean;
  fetching: boolean;
  pending: boolean;
  isError: boolean;
  data: CompareLoadResult | undefined;
  orientedComparison: StoredPreviewComparison | null;
  left: ComparePreviewHeader | null;
  right: ComparePreviewHeader | null;
}): CompareVisible {
  if (!input.listAllowsCompare) return { phase: "idle" };
  if (!input.firstId || !input.secondId || input.firstId === input.secondId)
    return { phase: "idle" };
  if (input.cancelled) {
    return {
      phase: "cancelled",
      comparison: blockedStoredComparison("incomplete", "cancelled"),
      left: null,
      right: null,
    };
  }
  if (input.fetching || input.pending) return { phase: "loading" };
  if (input.isError || !input.data) {
    return {
      phase: "error",
      comparison: blockedStoredComparison("unavailable", "validation_failed"),
      left: null,
      right: null,
    };
  }
  if (input.orientedComparison) {
    return {
      phase: "ready",
      comparison: input.orientedComparison,
      left: input.left,
      right: input.right,
    };
  }
  return {
    phase: "ready",
    comparison: input.data.comparison,
    left: null,
    right: null,
  };
}
