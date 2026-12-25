"use client";

import * as React from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { DataList, type ColumnDef } from "@/components/data-list";
import { DataListPagination } from "@/components/data-list/data-list-pagination";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { StatusPill } from "@/components/ui/status-pill";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { apiFetchResponse } from "@/lib/api/fetch";
import {
  enqueueViewingSync,
  getListViewingSyncProposalsUrl,
  getListViewingSyncQuarantineUrl,
  listViewingSyncRuns,
} from "@/lib/api/gen/endpoints/viewing-sync/viewing-sync";
import type {
  ViewingProposalRead,
  ViewingQuarantineRead,
  ViewingSyncRunRead,
} from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";

const PAGE_SIZES = [20, 50, 100];

const ACTION_TEXT: Record<string, string> = {
  upsert_progress: "Save the position",
  set_derived_watched: "Mark as watched",
  skip_manual: "No change: set by hand",
  skip_noise_floor: "No change: played for some seconds only",
  skip_local_newer: "No change: MiraMedia is newer",
  skip_no_op: "No change: same state",
};

const REASON_TEXT: Record<string, string> = {
  unmapped_user: "The user has no account here",
  missing_provider_ids: "The server has no IMDb, TMDB, or TVDB ID",
  zero_matches: "The title is not in the library",
  ambiguous_matches: "More than one title matches",
  multi_episode: "One file has more than one episode",
  no_playable_file: "The title has no imported file",
  clock_skew: "The play date is in the future",
};

const WRITES = new Set(["upsert_progress", "set_derived_watched"]);

export function proposalResult(row: Pick<ViewingProposalRead, "action" | "applied_at">): string {
  if (row.applied_at) return "Written";
  return WRITES.has(row.action) ? "Proposal only" : "Nothing to do";
}

const CONNECTOR_TEXT: Record<string, string> = {
  jellyfin: "Jellyfin",
  emby: "Emby",
  trakt: "Trakt",
};

/** The newest run of each connector. The list has the newest run first. */
export function latestRuns(runs: readonly ViewingSyncRunRead[]): ViewingSyncRunRead[] {
  return runs.filter((run, i) => runs.findIndex((r) => r.connector === run.connector) === i);
}

/** One line that describes the counters of a run. */
export function runSummary(run: ViewingSyncRunRead): string {
  const n = (key: string) => run.metrics[key] ?? 0;
  const proposals = n("proposed_progress_upserts") + n("proposed_watched_sets");
  const parts = [
    `${n("users_seen")} of ${n("users_mapped")} users read`,
    `${n("items_seen")} plays`,
    `${n("unique_matches")} matched`,
    `${n("quarantine_count")} without a match`,
    `${proposals} changes proposed`,
    `${n("applied")} written`,
  ];
  if (n("pushed")) {
    parts.push(`${n("pushed")} sent to ${CONNECTOR_TEXT[run.connector] ?? run.connector}`);
  }
  return parts.join(" · ");
}

function formatDate(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "Unknown";
}

function quarantineTitle(row: ViewingQuarantineRead): string {
  if (!row.series_name) return row.year ? `${row.title} (${row.year})` : row.title;
  return `${row.series_name} S${row.season ?? "?"}E${row.episode ?? "?"} ${row.title}`.trim();
}

const proposalColumns: ColumnDef<ViewingProposalRead>[] = [
  {
    id: "title",
    header: "Title",
    width: "minmax(0,2fr)",
    mobile: { role: "title" },
    render: (row) => <span className="break-words">{row.title ?? "Deleted title"}</span>,
  },
  {
    id: "user",
    header: "User",
    width: "minmax(0,1.5fr)",
    mobile: { role: "subtitle" },
    render: (row) => <span className="break-all">{row.user_email ?? row.connector_user_id}</span>,
  },
  {
    id: "action",
    header: "Change",
    width: "minmax(0,1.5fr)",
    mobile: { role: "meta" },
    render: (row) => ACTION_TEXT[row.action] ?? row.action,
  },
  {
    id: "result",
    header: "Result",
    width: "120px",
    mobile: { role: "meta" },
    render: (row) => proposalResult(row),
  },
  {
    id: "played",
    header: "Played",
    width: "170px",
    mobile: { role: "meta" },
    render: (row) => formatDate(row.remote_at),
  },
];

const quarantineColumns: ColumnDef<ViewingQuarantineRead>[] = [
  {
    id: "title",
    header: "Title",
    width: "minmax(0,2fr)",
    mobile: { role: "title" },
    render: (row) => <span className="break-words">{quarantineTitle(row)}</span>,
  },
  {
    id: "reason",
    header: "Reason",
    width: "minmax(0,1.5fr)",
    mobile: { role: "subtitle" },
    render: (row) => REASON_TEXT[row.reason] ?? row.reason,
  },
  {
    id: "ids",
    header: "IDs",
    width: "minmax(0,1.5fr)",
    mobile: { role: "meta" },
    render: (row) => (
      <span className="text-xs break-all text-muted-foreground">
        {Object.entries(row.provider_ids)
          .map(([name, id]) => `${name} ${id}`)
          .join(", ") || "None"}
      </span>
    ),
  },
  {
    id: "created",
    header: "Found",
    width: "170px",
    mobile: { role: "meta" },
    render: (row) => formatDate(row.created_at),
  },
];

export function ViewingSyncResults({ canRun }: { canRun: boolean }) {
  const qc = useQueryClient();
  const runs = useQuery({
    queryKey: qk.viewingSync.runs(),
    queryFn: ({ signal }) => listViewingSyncRuns({ limit: 10 }, { signal }),
    refetchInterval: (query) =>
      latestRuns(query.state.data ?? []).some((r) => r.status === "running") ? 5_000 : false,
  });
  const run = useMutation({
    mutationFn: () => enqueueViewingSync(),
    onSuccess: () => toast.success("Viewing sync started. The results show when it is complete."),
    onError: (error) => toast.error(apiErrorDetail(error, "The run could not start.")),
  });
  const latest = latestRuns(runs.data ?? []);
  // A new run brings new rows.
  const lastFinished = latest.map((r) => r.finished_at).join();
  React.useEffect(() => {
    if (lastFinished) void qc.invalidateQueries({ queryKey: qk.viewingSync.lists() });
  }, [qc, lastFinished]);

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <CardTitle>Results</CardTitle>
            <CardDescription>What the runs found, the newest result first.</CardDescription>
          </div>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={runs.isFetching}
              onClick={() => void qc.invalidateQueries({ queryKey: qk.viewingSync.all })}
            >
              Refresh
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={!canRun || run.isPending}
              onClick={() => run.mutate()}
            >
              Run now
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {runs.isError ? (
          <p role="alert" className="text-sm">
            The last run could not be loaded.
          </p>
        ) : latest.length > 0 ? (
          latest.map((last) => (
            <div key={last.id} className="space-y-1 text-sm">
              <p className="flex flex-wrap items-center gap-2">
                <StatusPill status={last.status} />
                {CONNECTOR_TEXT[last.connector] ?? last.connector} · {formatDate(last.started_at)}
              </p>
              <p className="text-muted-foreground">{runSummary(last)}</p>
              {last.error_redacted && <p role="alert">{last.error_redacted}</p>}
            </div>
          ))
        ) : (
          <p className="text-sm text-muted-foreground">
            {runs.isPending ? "Loading…" : "No run yet."}
          </p>
        )}
        <Tabs defaultValue="proposals">
          <TabsList>
            <TabsTrigger value="proposals">Proposals</TabsTrigger>
            <TabsTrigger value="quarantine">No match</TabsTrigger>
          </TabsList>
          <TabsContent value="proposals">
            <ResultList
              kind="proposals"
              url={getListViewingSyncProposalsUrl}
              columns={proposalColumns}
              emptyTitle="No proposals"
            />
          </TabsContent>
          <TabsContent value="quarantine">
            <ResultList
              kind="quarantine"
              url={getListViewingSyncQuarantineUrl}
              columns={quarantineColumns}
              emptyTitle="Each play has a match"
            />
          </TabsContent>
        </Tabs>
      </CardContent>
    </Card>
  );
}

function ResultList<Row extends { id: string }>({
  kind,
  url,
  columns,
  emptyTitle,
}: {
  kind: string;
  url: (params: { limit: number; offset: number }) => string;
  columns: ColumnDef<Row>[];
  emptyTitle: string;
}) {
  const [page, setPage] = React.useState(1);
  const [pageSize, setPageSize] = React.useState(PAGE_SIZES[0]!);
  const list = useQuery({
    queryKey: qk.viewingSync.list(kind, page, pageSize),
    placeholderData: keepPreviousData,
    queryFn: async ({ signal }) => {
      const response = await apiFetchResponse<Row[]>(
        url({ limit: pageSize, offset: (page - 1) * pageSize }),
        { signal },
      );
      return { rows: response.data, total: Number(response.headers.get("x-total-count") ?? 0) };
    },
  });
  if (list.isError)
    return (
      <p role="alert" className="text-sm">
        The results could not be loaded.{" "}
        <Button variant="outline" size="sm" onClick={() => void list.refetch()}>
          Retry
        </Button>
      </p>
    );
  const total = list.data?.total ?? 0;
  return (
    <div className="space-y-3">
      <DataList
        data={list.data?.rows ?? []}
        getId={(row) => row.id}
        columns={columns}
        loading={list.isPending}
        disableSelection
        pageSize={0}
        urlSync={false}
        mobile={{ mode: "cards" }}
        emptyTitle={emptyTitle}
        emptyDescription="Run viewing sync to get results."
      />
      {total > PAGE_SIZES[0]! && (
        <DataListPagination
          total={total}
          page={page}
          pageSize={pageSize}
          pageSizeOptions={PAGE_SIZES}
          onPageChange={setPage}
          onPageSizeChange={(size) => {
            setPageSize(size);
            setPage(1);
          }}
        />
      )}
    </div>
  );
}
