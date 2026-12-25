"use client";

import * as React from "react";
import Link from "next/link";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { LoaderCircle, Rss } from "lucide-react";

import { ExplanationReport } from "@/components/acquisition/acquisition-explanation";
import { DataList, type ColumnDef, type FacetDef, useListFilters } from "@/components/data-list";
import { StatCard } from "@/components/stats/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { StatusPill, type StatusTone } from "@/components/ui/status-pill";
import {
  explainFeedItem,
  getFeedOverview,
  listFeedItems,
} from "@/lib/api/gen/endpoints/feeds/feeds";
import type { FeedDecision, FeedItemRead, FeedSourceRead } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { STATUS_ERROR_MESSAGE, formatBytes, storageHealthTitleHref } from "@/lib/status";

const DECISIONS: Record<FeedDecision, { label: string; tone: StatusTone }> = {
  would_grab: { label: "Match", tone: "default" },
  already_have: { label: "Have it", tone: "secondary" },
  active_download: { label: "Downloading", tone: "secondary" },
  drop_score: { label: "Rejected", tone: "secondary" },
  not_wanted: { label: "Not wanted", tone: "secondary" },
  skipped_destination: { label: "Skipped", tone: "secondary" },
  deny_listed: { label: "Blocked", tone: "secondary" },
  unmatched: { label: "Not in library", tone: "secondary" },
  seen: { label: "Seen", tone: "secondary" },
  error: { label: "Error", tone: "destructive" },
};

const BACKENDS: Record<string, string> = {
  jackett: "Jackett",
  prowlarr: "Prowlarr",
  torznab: "Torznab",
  native: "Native",
};

const sourceName = (source: FeedSourceRead) => source.name ?? source.indexer_key;

const FACETS: FacetDef<FeedItemRead>[] = [
  {
    id: "decision",
    label: "Decision",
    options: Object.entries(DECISIONS)
      .filter(([value]) => value !== "seen")
      .map(([value, { label }]) => ({ value, label })),
    defaultOperator: "is",
    operators: ["is"],
    // The server filters.
    predicate: () => true,
  },
];

// DataList pages on the server when `onPaginationChange` is set; the URL owns the page.
const URL_OWNS_PAGE = () => {};

function leadText(minutes: number | null): string {
  if (minutes == null) return "No download after a match yet";
  if (minutes < 90) return `${Math.round(minutes)} minutes after the match on average`;
  return `${(minutes / 60).toFixed(1)} hours after the match on average`;
}

/** The score. For a title in the library it opens the explanation. */
function Score({ item, label }: { item: FeedItemRead; label: string }) {
  if (!item.media_name) return label;
  return (
    <ExplanationReport
      label={label}
      ariaLabel={`Explain ${item.title}`}
      description="This report scores the stored release again with the current rules. It does not search or download."
      load={(signal) => explainFeedItem(item.id, { signal })}
    />
  );
}

function SourceRow({ source }: { source: FeedSourceRead }) {
  const failing = source.consecutive_failures > 0;
  return (
    <li className="flex min-w-0 flex-col gap-1 rounded-lg px-3 py-2 ring-1 ring-foreground/10">
      <div className="flex min-w-0 items-center justify-between gap-2">
        <p className="min-w-0 truncate text-sm font-medium">{sourceName(source)}</p>
        <StatusPill
          status={!source.enabled ? "disabled" : failing ? "failed" : "ok"}
          label={!source.enabled ? "Off" : failing ? "Failing" : "OK"}
          variant={source.enabled && failing ? "destructive" : "secondary"}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        {BACKENDS[source.backend] ?? source.backend}
        {" · "}
        {source.last_success_at
          ? `last read ${new Date(source.last_success_at).toLocaleString()}`
          : "never read"}
      </p>
      {failing && source.enabled ? (
        <p className="text-xs break-words text-destructive">
          {source.last_error ?? "Unknown error"}, {source.consecutive_failures} in a row
          {source.next_poll_at
            ? `. Next try ${new Date(source.next_poll_at).toLocaleTimeString()}`
            : ""}
        </p>
      ) : null}
    </li>
  );
}

export function StatusFeedsPanel({ enabled }: { enabled: boolean }) {
  const list = useListFilters({ defaultPageSize: 50 });
  const filter = list.filters.find((active) => active.facetId === "decision");
  const params = {
    offset: (list.page - 1) * list.pageSize,
    limit: list.pageSize,
    ...(filter?.values[0] ? { decision: filter.values[0] as FeedDecision } : {}),
    ...(list.search.trim() ? { q: list.search.trim() } : {}),
  };

  const overview = useQuery({
    queryKey: qk.feeds.overview(),
    enabled,
    queryFn: ({ signal }) => getFeedOverview({ signal }),
  });
  const items = useQuery({
    queryKey: qk.feeds.items(params),
    enabled,
    placeholderData: keepPreviousData,
    queryFn: ({ signal }) => listFeedItems(params, { signal }),
  });

  const columns = React.useMemo<ColumnDef<FeedItemRead>[]>(
    () => [
      {
        id: "title",
        header: "Release",
        width: "minmax(0,1.6fr)",
        mobile: { role: "title" },
        render: (row) => <span className="text-sm break-words">{row.title}</span>,
      },
      {
        id: "media",
        header: "Title",
        width: "minmax(0,1fr)",
        mobile: { role: "subtitle" },
        render: (row) =>
          row.media_type && row.media_id && row.media_name ? (
            <Link
              className="text-sm underline"
              href={storageHealthTitleHref(row.media_type, row.media_id)}
            >
              {row.media_name}
            </Link>
          ) : (
            <span className="text-muted-foreground">—</span>
          ),
      },
      {
        id: "decision",
        header: "Decision",
        width: "120px",
        mobile: { role: "status" },
        render: (row) => (
          <StatusPill
            status={row.decision}
            label={DECISIONS[row.decision].label}
            variant={DECISIONS[row.decision].tone}
          />
        ),
      },
      {
        id: "score",
        header: "Score",
        width: "72px",
        mono: true,
        mobile: {
          role: "meta",
          order: 1,
          render: (row) => <Score item={row} label={`Score ${row.score ?? "—"}`} />,
        },
        render: (row) => <Score item={row} label={String(row.score ?? "—")} />,
      },
      {
        id: "size",
        header: "Size",
        width: "80px",
        hideBelow: "lg",
        mono: true,
        mobile: { role: "meta", order: 2 },
        render: (row) => (row.size ? formatBytes(row.size) : "—"),
      },
      {
        id: "seen",
        header: "Seen",
        width: "150px",
        hideBelow: "lg",
        mobile: { role: "meta", order: 0 },
        render: (row) => (
          <span className="text-xs">{new Date(row.first_seen_at).toLocaleString()}</span>
        ),
      },
    ],
    [],
  );

  if (overview.isError)
    return (
      <Alert variant="destructive">
        <AlertTitle>Failed to load the release feeds</AlertTitle>
        <AlertDescription className="flex items-center gap-2">
          {STATUS_ERROR_MESSAGE}
          <Button variant="outline" size="sm" onClick={() => void overview.refetch()}>
            Retry
          </Button>
        </AlertDescription>
      </Alert>
    );
  if (!overview.data)
    return (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <LoaderCircle className="h-4 w-4 animate-spin" />
        Loading release feeds…
      </p>
    );

  const { accuracy, decisions, sources } = overview.data;
  const total = Object.values(decisions).reduce((sum, count) => sum + count, 0);
  return (
    <>
      <p className="text-sm text-muted-foreground">
        {!overview.data.enabled
          ? "Release feeds are off. Turn them on in Settings, on the Indexers tab."
          : overview.data.start_downloads
            ? `Each feed is read every ${overview.data.poll_interval_minutes} minutes. A match starts the automatic search of the title.`
            : `Each feed is read every ${overview.data.poll_interval_minutes} minutes. MiraMedia only records what it would do.`}
      </p>
      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard title="Releases" footer="Stored for 14 days">
          {total}
        </StatCard>
        <StatCard title="Matched titles" footer={`${decisions.would_grab ?? 0} matching releases`}>
          {accuracy.matched_titles}
        </StatCard>
        <StatCard title="Downloaded later" footer={leadText(accuracy.average_lead_minutes)}>
          {accuracy.downloaded_titles}
        </StatCard>
      </div>
      {sources.length > 0 && (
        <section className="flex min-w-0 flex-col gap-2">
          <h2 className="text-sm font-medium">Feeds</h2>
          <ul className="grid min-w-0 gap-2 lg:grid-cols-2">
            {sources.map((source) => (
              <SourceRow key={source.id} source={source} />
            ))}
          </ul>
        </section>
      )}
      <DataList<FeedItemRead>
        data={items.data?.items ?? []}
        getId={(row) => row.id}
        columns={columns}
        facets={FACETS}
        disableSelection
        listState={list}
        pageSize={50}
        totalCount={items.data?.total}
        onPaginationChange={URL_OWNS_PAGE}
        searchPlaceholder="Search releases…"
        loading={!items.data && !items.isError}
        errorContent={
          items.isError ? (
            <Alert variant="destructive">
              <AlertTitle>Failed to load the releases</AlertTitle>
              <AlertDescription className="flex items-center gap-2">
                {STATUS_ERROR_MESSAGE}
                <Button variant="outline" size="sm" onClick={() => void items.refetch()}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          ) : undefined
        }
        density="compact"
        emptyIcon={<Rss />}
        emptyTitle="No releases"
        emptyDescription="The list fills when MiraMedia reads the feeds."
      />
    </>
  );
}
