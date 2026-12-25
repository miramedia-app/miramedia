"use client";

import * as React from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { useEventStream } from "@/hooks/use-event-stream";
import { apiFetchResponse } from "@/lib/api/fetch";
import { getAllTorrents, getGetAllTorrentsUrl } from "@/lib/api/gen/endpoints/torrents/torrents";
import type { RichTorrent as RichTorrentModel } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { getTorrentStatusString } from "@/lib/utils";

export type RichTorrent = RichTorrentModel;

export type TorrentsListPage = {
  items: RichTorrent[];
  total: number | null;
};

const ACTIVE_POLL_MS = 5000;
const IDLE_POLL_MS = 60000;

/** Poll while a download is active so the progress bar can move; otherwise a 60s SSE backstop. */
export function torrentsListRefetchInterval(page: TorrentsListPage | undefined): number {
  const hasActive = (page?.items ?? []).some(
    (t) => getTorrentStatusString(t.status) === "Downloading",
  );
  return hasActive ? ACTIVE_POLL_MS : IDLE_POLL_MS;
}

/** Single-page torrents list fetch — no client page-walking. */
export async function fetchTorrentsPage(
  page: number,
  pageSize: number,
  signal?: AbortSignal,
): Promise<TorrentsListPage> {
  const { data: items, headers } = await apiFetchResponse<RichTorrent[]>(
    getGetAllTorrentsUrl({
      limit: pageSize,
      offset: (page - 1) * pageSize,
      // Progress/peers/speed are not DB columns. Paginated live RPC is the
      // source of truth (same as the movie/show torrent tables).
      live: true,
    }),
    { method: "GET", signal },
  );
  const raw = headers.get("x-total-count");
  const parsed = raw == null ? NaN : Number(raw);
  const total = Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
  return { items, total };
}

/**
 * Full torrents list (all pages) — DB-only (no live RPC) so it stays cheap.
 * Used only while a search is active so the DataList can match across every
 * page instead of the loaded server page. Live progress is not needed while
 * searching; results still link to the live detail views.
 */
export async function fetchAllTorrents(signal?: AbortSignal): Promise<RichTorrent[]> {
  return getAllTorrents({ live: false }, { signal });
}

/**
 * Full-list fetch gated on `enabled` (search active). Kept separate from the
 * paginated query so the two never contend on one cache key.
 */
export function useTorrentsSearchAll(enabled: boolean) {
  return useQuery({
    queryKey: qk.torrents.searchAll(),
    queryFn: ({ signal }) => fetchAllTorrents(signal),
    enabled,
    staleTime: 10_000,
  });
}

function invalidateTorrentListQueries(qc: QueryClient) {
  void qc.invalidateQueries({ queryKey: qk.torrents.list() });
  void qc.invalidateQueries({ queryKey: qk.torrents.searchAll() });
}

/**
 * Server-paginated torrents dashboard query + SSE invalidation for the
 * current page. Search/sort/facets stay page-local in the DataList.
 */
export function useTorrentsList(page: number, pageSize: number) {
  const qc = useQueryClient();
  const listKey = React.useMemo(() => qk.torrents.list(page, pageSize), [page, pageSize]);

  const torrentsQuery = useQuery({
    queryKey: listKey,
    queryFn: ({ signal }) => fetchTorrentsPage(page, pageSize, signal),
    placeholderData: (prev) => prev,
    // Live RPC on each fetch; poll at 5s while something is downloading so
    // the progress bar moves. 60s otherwise, with SSE as the primary
    // invalidation path when the stream is healthy.
    refetchInterval: (q) => torrentsListRefetchInterval(q.state.data),
    refetchIntervalInBackground: false,
  });

  // Status ticks coalesce one paged-list and DB search refetch. Create, delete,
  // and refresh still bust both immediately. Search stays DB-only (`live: false`).
  const pendingListInvalidate = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const queueListInvalidate = React.useCallback(() => {
    if (pendingListInvalidate.current) return;
    pendingListInvalidate.current = setTimeout(() => {
      pendingListInvalidate.current = null;
      invalidateTorrentListQueries(qc);
    }, 250);
  }, [qc]);
  React.useEffect(() => {
    return () => {
      if (pendingListInvalidate.current) clearTimeout(pendingListInvalidate.current);
    };
  }, []);

  useEventStream({
    handlers: {
      "torrent.updated": (d: unknown) => {
        const id = (d as { id?: string } | null)?.id;
        if (id) void qc.invalidateQueries({ queryKey: qk.torrents.detail(id) });
        queueListInvalidate();
      },
      "torrent.created": () => {
        invalidateTorrentListQueries(qc);
      },
      "torrent.deleted": (d: unknown) => {
        const id = (d as { id?: string } | null)?.id;
        invalidateTorrentListQueries(qc);
        if (id) qc.removeQueries({ queryKey: qk.torrents.detail(id) });
      },
      "torrent.screened": (d: unknown) => {
        const title = (d as { title?: string } | null)?.title;
        toast.warning("Download removed by screening", {
          description: `${title ?? "A release"} has no real video. It is blocked now.`,
        });
      },
      "torrent.refresh": () => {
        invalidateTorrentListQueries(qc);
      },
      "import.updated": (d: unknown) => {
        const torrentId = (d as { torrent_id?: string } | null)?.torrent_id;
        if (torrentId) void qc.invalidateQueries({ queryKey: qk.torrents.detail(torrentId) });
        queueListInvalidate();
      },
    },
    onReconnect: queueListInvalidate,
  });

  return torrentsQuery;
}
