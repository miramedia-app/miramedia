"use client";

import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import * as React from "react";
import { ApiError } from "@/lib/api/fetch";
import {
  cancelEncodePreview,
  createEncodePreview,
  getEncodePreview,
  listEncodePreviewItems,
  listEncodePreviews,
} from "@/lib/api/gen/endpoints/encode/encode";
import type { EncodePreviewHeader, EncodePreviewItemsPage } from "@/lib/api/gen/models";
import { apiErrorDetail } from "@/lib/api/error-detail";

export type { EncodePreviewHeader, EncodePreviewItemsPage };

const PREVIEW_ITEM_PAGE_SIZE = 50;

const previewKeys = {
  all: ["encode", "preview"] as const,
  list: () => [...previewKeys.all, "list"] as const,
  detail: (id: string) => [...previewKeys.all, "detail", id] as const,
  // Prefix for every offset and limit of one report. invalidateQueries matches
  // this prefix, including page 2. https://tanstack.com/query/v5/docs/framework/react/guides/query-invalidation
  itemsFor: (id: string) => [...previewKeys.all, "items", id] as const,
  items: (id: string, offset: number, limit: number) =>
    [...previewKeys.itemsFor(id), offset, limit] as const,
};

type ItemPageSelection = {
  reportId: string;
  page: number;
};

function itemPageCountFor(total: number): number {
  if (!Number.isFinite(total) || total <= 0) return 1;
  return Math.ceil(total / PREVIEW_ITEM_PAGE_SIZE);
}

function boundItemPage(page: number, total: number | null): number {
  const whole = Number.isFinite(page) ? Math.trunc(page) : 1;
  const next = whole < 1 ? 1 : whole;
  if (total == null) return next;
  const last = itemPageCountFor(total);
  return next > last ? last : next;
}

function pageMatchesRequest(
  page: EncodePreviewItemsPage | undefined,
  reportId: string | null,
  offset: number,
  limit: number,
): page is EncodePreviewItemsPage {
  return (
    page !== undefined &&
    reportId !== null &&
    page.preview_id === reportId &&
    page.offset === offset &&
    page.limit === limit
  );
}

function terminalItemsRevision(id: string, header: EncodePreviewHeader): string {
  return [
    id,
    header.finished_at,
    header.engine_status,
    header.wrapper_status,
    String(header.processed_count),
    String(header.counts_complete),
  ].join("|");
}

async function refreshTerminalPreviewItems(qc: QueryClient, previewId: string) {
  const itemsKey = previewKeys.itemsFor(previewId);
  // The first item fetch has no cached data, so invalidateQueries reuses it.
  // Cancel that fetch and wait. The next read then starts after the terminal header.
  // The key is the report prefix, so the active page (including page 2) refreshes.
  await qc.cancelQueries({ queryKey: itemsKey });
  await qc.invalidateQueries({ queryKey: itemsKey });
}

export class PreviewStoreUnavailableError extends Error {
  constructor() {
    super("Encode preview store unavailable");
    this.name = "PreviewStoreUnavailableError";
  }
}

function isActive(header: EncodePreviewHeader): boolean {
  return !header.terminal;
}

function pollInterval(header: EncodePreviewHeader | undefined): number | false {
  if (!header) return false;
  return isActive(header) ? 5000 : false;
}

function listPollInterval(
  rows: EncodePreviewHeader[] | undefined,
  unavailable: boolean,
): number | false {
  if (unavailable || !rows?.some(isActive)) return false;
  return 5000;
}

function apiStatus(err: unknown): number | undefined {
  return err instanceof ApiError ? err.status : undefined;
}

async function fetchPreviewList(signal?: AbortSignal): Promise<EncodePreviewHeader[]> {
  try {
    const data = await listEncodePreviews({ offset: 0, limit: 20 }, { signal });
    return data.items;
  } catch (err) {
    if (apiStatus(err) === 503) throw new PreviewStoreUnavailableError();
    throw err instanceof ApiError ? new Error("Failed to load encode previews") : err;
  }
}

async function fetchPreviewHeader(
  previewId: string,
  signal?: AbortSignal,
): Promise<EncodePreviewHeader> {
  try {
    return await getEncodePreview(previewId, { signal });
  } catch (err) {
    if (apiStatus(err) === 503) throw new PreviewStoreUnavailableError();
    throw err instanceof ApiError ? new Error("Failed to load encode preview") : err;
  }
}

async function fetchPreviewItems(
  previewId: string,
  offset: number,
  limit: number,
  signal?: AbortSignal,
): Promise<EncodePreviewItemsPage> {
  try {
    return await listEncodePreviewItems(previewId, { offset, limit }, { signal });
  } catch (err) {
    if (apiStatus(err) === 503) throw new PreviewStoreUnavailableError();
    throw err instanceof ApiError ? new Error("Failed to load encode preview items") : err;
  }
}

export function useEncodePreview() {
  const qc = useQueryClient();
  const [selectedId, setSelectedIdState] = React.useState<string | null>(null);
  const [itemPageState, setItemPageState] = React.useState<ItemPageSelection | null>(null);
  const rangeFix = React.useRef<string | null>(null);
  const [storageUnavailable, setStorageUnavailable] = React.useState(false);

  const setSelectedId = React.useCallback((id: string | null) => {
    setSelectedIdState(id);
    setItemPageState((current) => {
      if (!id) return null;
      if (current?.reportId === id && current.page === 1) return current;
      return { reportId: id, page: 1 };
    });
  }, []);

  const list = useQuery({
    queryKey: previewKeys.list(),
    queryFn: async ({ signal }) => {
      try {
        const items = await fetchPreviewList(signal);
        setStorageUnavailable(false);
        return items;
      } catch (err) {
        if (err instanceof PreviewStoreUnavailableError) {
          setStorageUnavailable(true);
          qc.setQueryData(previewKeys.list(), undefined);
        }
        throw err;
      }
    },
    // Stale time is not a poll timer. Return false when storage is down: the
    // cached rows stay, because setQueryData(undefined) does not remove them.
    // https://tanstack.com/query/v5/docs/framework/react/guides/polling
    refetchInterval: (query) => listPollInterval(query.state.data, storageUnavailable),
    refetchOnWindowFocus: true,
  });

  const resolvedId = React.useMemo(() => {
    if (selectedId) return selectedId;
    const items = list.data ?? [];
    const active = items.find((row) => isActive(row));
    if (active) return active.preview_id;
    return items[0]?.preview_id ?? null;
  }, [list.data, selectedId]);

  // Page is valid only for the report stored with it. A new id uses page 1 in
  // this render, so the items request does not use the previous report's offset.
  const itemPage = itemPageState?.reportId === resolvedId ? itemPageState.page : 1;
  const offset = (itemPage - 1) * PREVIEW_ITEM_PAGE_SIZE;
  const limit = PREVIEW_ITEM_PAGE_SIZE;

  React.useEffect(() => {
    if (!resolvedId) return;
    setItemPageState((current) => {
      if (current?.reportId === resolvedId) return current;
      return { reportId: resolvedId, page: 1 };
    });
  }, [resolvedId]);

  const preview = useQuery({
    queryKey: previewKeys.detail(resolvedId ?? "none"),
    enabled: Boolean(resolvedId) && !storageUnavailable,
    queryFn: async ({ signal }) => {
      if (!resolvedId) throw new Error("No preview selected");
      try {
        const header = await fetchPreviewHeader(resolvedId, signal);
        setStorageUnavailable(false);
        return header;
      } catch (err) {
        if (err instanceof PreviewStoreUnavailableError) {
          setStorageUnavailable(true);
          qc.setQueryData(previewKeys.detail(resolvedId), undefined);
        }
        throw err;
      }
    },
    refetchInterval: (q) => pollInterval(q.state.data),
  });

  const observedHeader = React.useRef<{ id: string; terminal: boolean } | null>(null);
  const refreshedTerminal = React.useRef<string | null>(null);

  React.useEffect(() => {
    const header = preview.data;
    if (!header || !resolvedId) return;

    const previous = observedHeader.current;
    observedHeader.current = { id: resolvedId, terminal: header.terminal };
    if (!header.terminal) return;

    qc.setQueryData<EncodePreviewHeader[]>(previewKeys.list(), (rows) => {
      if (!rows) return rows;
      return rows.map((row) => (row.preview_id === resolvedId ? header : row));
    });

    const becameTerminal = previous?.id === resolvedId && !previous.terminal;
    const revision = terminalItemsRevision(resolvedId, header);
    if (!becameTerminal || refreshedTerminal.current === revision) return;
    refreshedTerminal.current = revision;
    void refreshTerminalPreviewItems(qc, resolvedId);
  }, [preview.data, resolvedId, qc]);

  const items = useQuery({
    queryKey: previewKeys.items(resolvedId ?? "none", offset, limit),
    enabled:
      Boolean(resolvedId) &&
      !storageUnavailable &&
      Boolean(preview.data) &&
      (preview.data!.processed_count > 0 || preview.data!.terminal),
    // No placeholderData. The previous report's rows must not fill the next page.
    queryFn: async ({ signal }) => {
      if (!resolvedId) throw new Error("No preview selected");
      try {
        const page = await fetchPreviewItems(resolvedId, offset, limit, signal);
        setStorageUnavailable(false);
        return page;
      } catch (err) {
        if (err instanceof PreviewStoreUnavailableError) {
          setStorageUnavailable(true);
          qc.setQueryData(previewKeys.items(resolvedId, offset, limit), undefined);
        }
        throw err;
      }
    },
    refetchInterval: () => pollInterval(preview.data),
  });

  const alignedPage =
    !storageUnavailable && pageMatchesRequest(items.data, resolvedId, offset, limit)
      ? items.data
      : undefined;
  const itemPageCount = alignedPage ? itemPageCountFor(alignedPage.total) : 1;

  React.useEffect(() => {
    if (!resolvedId || !alignedPage) return;
    // A page inside the known total ends the cycle. The next out-of-range
    // visit can correct once. Page 1 stays valid when the count is at least 1.
    if (itemPage <= itemPageCount) {
      rangeFix.current = null;
      return;
    }
    const marker = `${resolvedId}:${offset}:${alignedPage.total}`;
    if (rangeFix.current === marker) return;
    rangeFix.current = marker;
    setItemPageState({ reportId: resolvedId, page: itemPageCount });
  }, [alignedPage, itemPage, itemPageCount, offset, resolvedId]);

  const setItemPage = React.useCallback(
    (next: number) => {
      if (!resolvedId) return;
      const page = boundItemPage(next, alignedPage ? alignedPage.total : null);
      setItemPageState((current) => {
        if (current?.reportId === resolvedId && current.page === page) return current;
        return { reportId: resolvedId, page };
      });
    },
    [alignedPage, resolvedId],
  );

  const hasKnownActive = React.useMemo(() => {
    if (storageUnavailable) return false;
    if (preview.data && isActive(preview.data)) return true;
    return (list.data ?? []).some((row) => {
      if (resolvedId && row.preview_id === resolvedId && preview.data) {
        return isActive(preview.data);
      }
      return isActive(row);
    });
  }, [list.data, preview.data, resolvedId, storageUnavailable]);

  const launch = useMutation({
    mutationFn: async () => {
      try {
        return await createEncodePreview({ limit_files: 2000, time_budget_seconds: 1800 });
      } catch (err) {
        const status = apiStatus(err);
        if (status === 503) throw new PreviewStoreUnavailableError();
        if (status === 409) {
          throw new Error(
            apiErrorDetail(
              err instanceof ApiError ? { detail: err.detail } : undefined,
              "Another encode preview is already active or storage is full.",
            ),
          );
        }
        if (err instanceof ApiError) {
          throw new Error(
            apiErrorDetail({ detail: err.detail }, "Could not start encode preview."),
          );
        }
        throw err;
      }
    },
    onSuccess: async (header) => {
      setStorageUnavailable(false);
      setSelectedId(header.preview_id);
      await qc.invalidateQueries({ queryKey: previewKeys.all });
    },
    onError: (err) => {
      if (err instanceof PreviewStoreUnavailableError) setStorageUnavailable(true);
    },
  });

  const cancel = useMutation({
    mutationFn: async (previewId: string) => {
      try {
        return await cancelEncodePreview(previewId);
      } catch (err) {
        const status = apiStatus(err);
        if (status === 503) throw new PreviewStoreUnavailableError();
        if (err instanceof ApiError) {
          throw new Error(
            apiErrorDetail(
              { detail: err.detail },
              status === 409
                ? "This preview is already finished."
                : "Could not cancel encode preview.",
            ),
          );
        }
        throw err;
      }
    },
    onSuccess: async (header) => {
      setStorageUnavailable(false);
      qc.setQueryData(previewKeys.detail(header.preview_id), header);
      await qc.invalidateQueries({ queryKey: previewKeys.all });
    },
    onError: (err) => {
      if (err instanceof PreviewStoreUnavailableError) setStorageUnavailable(true);
    },
  });

  const header = storageUnavailable ? undefined : preview.data;

  return {
    list,
    preview: { ...preview, data: header },
    items: { ...items, data: alignedPage },
    resolvedId,
    setSelectedId,
    storageUnavailable,
    hasKnownActive,
    launch,
    cancel,
    itemPage,
    itemPageCount,
    setItemPage,
  };
}
