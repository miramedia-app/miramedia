"use client";

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { useImportsQueueActions } from "@/hooks/use-imports-queue-actions";
import {
  pruneQueuedScanIds,
  useImportsQueueObservation,
} from "@/hooks/use-imports-queue-observation";
import { getCounts, getScanStatus, listImports } from "@/lib/api/gen/endpoints/imports/imports";
import type { ScanRunStatus } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { apiTabFromBucketFilter, effectiveChoice, importsListViewState } from "@/lib/imports";
import type { ImportItem, ImportTabApi, ScanImport, StagedChoice } from "@/lib/imports";

export { pruneQueuedScanIds };

/**
 * Single-page imports list fetch — no client page-walking. A non-empty `q`
 * filters server-side (trimmed + lowercased substring); "" is omitted.
 */
export async function fetchImportsPage(
  apiTab: ImportTabApi,
  page: number,
  pageSize: number,
  signal?: AbortSignal,
  q = "",
): Promise<{ items: ImportItem[]; total: number }> {
  const offset = (page - 1) * pageSize;
  const data = await listImports(
    q ? { tab: apiTab, offset, limit: pageSize, q } : { tab: apiTab, offset, limit: pageSize },
    { signal },
  );
  return { items: data.items, total: data.total };
}

/**
 * Orchestrates the imports queue: list/scan/counts queries, SSE-driven
 * invalidation, progress/scan toasts, optimistic "queued" + staged-choice
 * state, and every resolve/ignore/retry/import mutation. The route page owns
 * only presentation (columns, dialogs, DataList) over the returned contract.
 *
 * `filterParam`, `page`, `pageSize` and `searchText` are the committed list
 * state (the URL). The list is filtered server-side by the trimmed text, which
 * comes back as `searchQuery`. Polling, confirmation wording, toast copy, and
 * cache invalidation are preserved from the original page implementation.
 */
export function useImportsQueue(
  filterParam: string | null,
  page: number,
  pageSize: number,
  searchText = "",
) {
  const qc = useQueryClient();
  const apiTab = React.useMemo(() => apiTabFromBucketFilter(filterParam), [filterParam]);

  const [stagedByScan, setStagedByScan] = React.useState<Record<string, StagedChoice>>({});

  // `trim()` is ECMAScript trim, the same set the server strips; the server
  // folds case.
  const searchQuery = searchText.trim();
  const request = { tab: apiTab, q: searchQuery, page };

  const listQuery = useQuery({
    queryKey: qk.imports.list(request.tab, request.page, pageSize, request.q),
    queryFn: ({ signal }) =>
      fetchImportsPage(request.tab, request.page, pageSize, signal, request.q),
    // The global provider defaults to 60s; event invalidation and page
    // changes must always reach the server.
    staleTime: 0,
    // Keep the previous page visible only within the same tab and search;
    // another tab or query must not flash the old rows.
    placeholderData: (previousData, previousQuery) => {
      const prevKey = previousQuery?.queryKey;
      return prevKey?.[2] === request.tab && prevKey?.[5] === request.q ? previousData : undefined;
    },
  });

  const scanStatusQuery = useQuery<ScanRunStatus>({
    queryKey: [...qk.imports.scan(), "status"],
    queryFn: ({ signal }) => getScanStatus({ signal }),
    // SSE drives import invalidation; this backstop only kicks in while a
    // scan is running and the event stream has dropped.
    refetchInterval: (q) => (q.state.data?.state === "running" ? 10000 : false),
    refetchIntervalInBackground: false,
  });

  // Background-import progress feed. ``importing`` = scan rows still queued for
  // a worker. SSE invalidates this key as rows complete; the interval is a
  // backstop while a batch is in flight in case the stream drops.
  const countsQuery = useQuery({
    queryKey: [...qk.imports.counts()],
    queryFn: ({ signal }) => getCounts({ signal }),
    refetchInterval: (q) => ((q.state.data?.importing ?? 0) > 0 ? 5000 : false),
    refetchIntervalInBackground: false,
  });
  const importing = countsQuery.data?.importing ?? 0;
  const importTotal = countsQuery.data?.import_total ?? 0;

  const items: ImportItem[] = React.useMemo(() => listQuery.data?.items ?? [], [listQuery.data]);
  const isLoading = listQuery.isLoading || listQuery.isFetching;
  const listView = importsListViewState({ isError: listQuery.isError, count: items.length });
  const scanState = scanStatusQuery.data?.state ?? "idle";

  const { queuedScanIds, markQueued, unmarkQueued, triggerScan } = useImportsQueueObservation(qc, {
    importing,
    importTotal,
    scanState,
    scanStatusData: scanStatusQuery.data,
    items,
    listQueryData: listQuery.data,
  });

  const refreshAll = React.useCallback(() => {
    void qc.invalidateQueries({ queryKey: qk.imports.all });
  }, [qc]);

  const effectiveChoiceFor = React.useCallback(
    (item: ScanImport): StagedChoice | null => effectiveChoice(item, stagedByScan[item.id]),
    [stagedByScan],
  );

  const {
    busyId,
    resolveTorrentRetry,
    pickScanCandidate,
    pickProviderCandidate,
    resolveIntegrity,
    ignoreItem,
    bulkRetry,
    bulkImport,
  } = useImportsQueueActions({
    refreshAll,
    markQueued,
    unmarkQueued,
    queuedScanIds,
    setStagedByScan,
    effectiveChoiceFor,
  });

  return {
    apiTab,
    searchQuery,
    items,
    totalCount: listQuery.data?.total,
    isLoading,
    listView,
    refreshFailed: listQuery.isError && listView === "list",
    refetchList: listQuery.refetch,
    scanState,
    busyId,
    stagedByScan,
    setStagedByScan,
    queuedScanIds,
    effectiveChoiceFor,
    refreshAll,
    triggerScan,
    resolveTorrentRetry,
    pickScanCandidate,
    pickProviderCandidate,
    resolveIntegrity,
    ignoreItem,
    bulkRetry,
    bulkImport,
  };
}
