"use client";

import * as React from "react";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { useEventStream } from "@/hooks/use-event-stream";
import { apiFetchResponse } from "@/lib/api/fetch";
import { getGetAllTorrentsUrl } from "@/lib/api/gen/endpoints/torrents/torrents";
import type { GetAllTorrentsParams, RichTorrent as RichTorrentModel } from "@/lib/api/gen/models";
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

/** Search, filters and sort of the list. The server applies them to all rows. */
export type TorrentsListQuery = Pick<
  GetAllTorrentsParams,
  "q" | "status" | "quality" | "media_type" | "sort"
>;

export async function fetchTorrentsPage(
  page: number,
  pageSize: number,
  query: TorrentsListQuery = {},
  signal?: AbortSignal,
): Promise<TorrentsListPage> {
  const { data: items, headers } = await apiFetchResponse<RichTorrent[]>(
    getGetAllTorrentsUrl({
      ...query,
      limit: pageSize,
      offset: (page - 1) * pageSize,
      // Progress/peers/speed are not DB columns, so ask the download client.
      live: true,
    }),
    { method: "GET", signal },
  );
  const raw = headers.get("x-total-count");
  const parsed = raw == null ? NaN : Number(raw);
  const total = Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
  return { items, total };
}

function invalidateTorrentListQueries(qc: QueryClient) {
  void qc.invalidateQueries({ queryKey: qk.torrents.list() });
}

/** One page of the downloads, with a refresh for each event of a download. */
export function useTorrentsList(page: number, pageSize: number, query: TorrentsListQuery) {
  const qc = useQueryClient();

  const torrentsQuery = useQuery({
    queryKey: qk.torrents.list(page, pageSize, query),
    queryFn: ({ signal }) => fetchTorrentsPage(page, pageSize, query, signal),
    placeholderData: (prev) => prev,
    // Live RPC on each fetch; poll at 5s while something is downloading so
    // the progress bar moves. 60s otherwise, with SSE as the primary
    // invalidation path when the stream is healthy.
    refetchInterval: (q) => torrentsListRefetchInterval(q.state.data),
    refetchIntervalInBackground: false,
  });

  // Status ticks coalesce one refetch. Create, delete, and refresh are immediate.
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
