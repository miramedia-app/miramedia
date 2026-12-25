"use client";
import * as React from "react";
import { useSearchParams } from "next/navigation";
import { toast } from "sonner";
import {
  Ban,
  Film,
  LoaderCircle,
  Pause,
  Play,
  RotateCcw,
  ScanLine,
  TriangleAlert,
} from "lucide-react";
import { AdminAccessRequired } from "@/components/admin-access-required";
import { DashboardHeader } from "@/components/dashboard-header";
import { useUser } from "@/components/providers/user-provider";
import {
  DataList,
  DataListEmpty,
  DataListRefreshError,
  readListPagination,
  type BulkAction,
  type ColumnDef,
  type FacetDef,
  type GroupByDef,
  type MobileAction,
} from "@/components/data-list";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { StatusPill } from "@/components/ui/status-pill";
import { MetaPill, TypePill } from "@/components/ui/type-pill";
import { useEncodeQueue } from "@/hooks/use-encode-queue";
import { formatBytes } from "@/lib/status";
import { encodeTabFromFilter, type EncodeJob } from "@/lib/encode-queue";

const isActive = (j: EncodeJob) => j.status === "pending" || j.status === "running";
const canRetry = (j: EncodeJob) => j.status === "failed" || j.status === "cancelled";
const jobTitle = (j: EncodeJob) => j.title ?? "Unknown file";

function formatEta(seconds: number): string {
  if (seconds < 60) return `${seconds}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  return `${Math.floor(seconds / 3600)}h ${Math.round((seconds % 3600) / 60)}m`;
}

// The server applies the Status group, so the facet must not re-filter the page.
const ENCODE_FACETS: FacetDef<EncodeJob>[] = [
  {
    id: "group",
    label: "Status",
    options: [
      { value: "active", label: "Active" },
      { value: "history", label: "History" },
    ],
    predicate: () => true,
  },
];

const ENCODE_GROUPINGS: GroupByDef<EncodeJob>[] = [
  {
    id: "group",
    label: "Status",
    getGroup: (j) =>
      isActive(j)
        ? { key: "active", label: "Active", sortOrder: 0 }
        : { key: "history", label: "History", sortOrder: 1 },
  },
];

const searchMatch = (j: EncodeJob, q: string) =>
  [jobTitle(j), j.kind, j.status, j.error ?? ""].some((v) => v.toLowerCase().includes(q));

function TitleCell({ job: j }: { job: EncodeJob }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 pr-4">
      <span className="truncate text-sm font-medium" title={jobTitle(j)}>
        {jobTitle(j)}
      </span>
      {j.error ? (
        <span className="line-clamp-2 text-xs break-words text-destructive">{j.error}</span>
      ) : (
        <span className="truncate text-xs text-muted-foreground">
          {formatBytes(j.source_size_bytes)}
        </span>
      )}
    </div>
  );
}

const COLUMNS: ColumnDef<EncodeJob>[] = [
  {
    id: "title",
    header: "Title",
    width: "minmax(0,1fr)",
    mobile: { role: "title" },
    render: (j) => <TitleCell job={j} />,
  },
  {
    id: "type",
    header: "Type",
    width: "84px",
    mobile: { role: "meta", order: 1 },
    render: (j) => <TypePill>{j.kind === "episode" ? "Episode" : "Movie"}</TypePill>,
  },
  {
    id: "progress",
    header: "Progress",
    width: "220px",
    mobile: { role: "progress" },
    render: (j) =>
      j.status === "running" ? (
        <div className="flex w-full min-w-0 flex-col gap-0.5 pr-4">
          <Progress
            aria-label={`Encode progress for ${jobTitle(j)}`}
            value={j.progress_pct}
            className="h-1.5 w-full"
          />
          <div className="grid w-full min-w-0 grid-cols-3 items-center text-[11px] text-muted-foreground tabular-nums">
            <span className="truncate text-start">{j.speed ?? "—"}</span>
            <span className="truncate text-center">
              {j.eta_seconds != null ? formatEta(j.eta_seconds) : "—"}
            </span>
            <span className="truncate text-end">{j.progress_pct.toFixed(1)}%</span>
          </div>
        </div>
      ) : j.status === "completed" && j.output_size_bytes != null ? (
        <MetaPill className="tabular-nums">
          {formatBytes(j.source_size_bytes)} → {formatBytes(j.output_size_bytes)}
        </MetaPill>
      ) : null,
  },
  {
    id: "status",
    header: "Status",
    width: "112px",
    mobile: { role: "status" },
    render: (j) => <StatusPill status={j.status} className="shrink-0" />,
  },
];

// DataList pages on the server when `onPaginationChange` is set; the URL owns the page.
const URL_OWNS_PAGE = () => {};

export default function EncodesPage() {
  const { user } = useUser();
  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Encodes" }]}
      />
      {user?.is_superuser ? (
        <EncodeQueue />
      ) : (
        <main className="p-4 pt-0">
          <AdminAccessRequired />
        </main>
      )}
    </>
  );
}

function EncodeQueue() {
  const searchParams = useSearchParams();
  const tab = encodeTabFromFilter(searchParams.get("f"));
  const { page, pageSize } = readListPagination(searchParams);
  const { status, jobs, action, bulk } = useEncodeQueue(tab, page, pageSize);
  const s = status.data;
  const busy = action.isPending || bulk.isPending;

  const runBulk = React.useCallback(
    (kind: "cancel" | "retry", items: EncodeJob[]) => {
      const eligible = items.filter(kind === "cancel" ? isActive : canRetry);
      if (!eligible.length) {
        toast.info(
          kind === "cancel"
            ? "No pending or running encodes in selection"
            : "No failed or cancelled encodes in selection",
        );
        return;
      }
      bulk.mutate({ action: kind, items: eligible });
    },
    [bulk],
  );

  const bulkActions = React.useMemo<BulkAction<EncodeJob>[]>(
    () => [
      {
        id: "retry",
        label: "Retry",
        icon: <RotateCcw className="h-3.5 w-3.5" />,
        variant: "secondary",
        disabled: busy,
        onRun: (items) => runBulk("retry", items),
      },
      {
        id: "cancel",
        label: "Cancel",
        icon: <Ban className="h-3.5 w-3.5" />,
        variant: "destructive",
        disabled: busy,
        onRun: (items) => runBulk("cancel", items),
      },
    ],
    [busy, runBulk],
  );

  const mobileActions = (j: EncodeJob): MobileAction[] =>
    isActive(j)
      ? [
          {
            id: "cancel",
            label: "Cancel encode",
            icon: <Ban />,
            destructive: true,
            disabled: busy,
            onSelect: () => action.mutate({ action: "cancel", id: j.id }),
          },
        ]
      : canRetry(j)
        ? [
            {
              id: "retry",
              label: "Retry encode",
              icon: <RotateCcw />,
              disabled: busy,
              onSelect: () => action.mutate({ action: "retry", id: j.id }),
            },
          ]
        : [];

  const renderRowActions = (j: EncodeJob) =>
    isActive(j) ? (
      <Button
        variant="ghost"
        size="icon"
        className="h-7 w-7 text-muted-foreground"
        disabled={busy}
        onClick={() => action.mutate({ action: "cancel", id: j.id })}
        title="Cancel encode"
        aria-label="Cancel encode"
      >
        <Ban className="h-3.5 w-3.5" />
      </Button>
    ) : canRetry(j) ? (
      <Button
        variant="ghost"
        size="icon"
        className="h-7 w-7 text-muted-foreground"
        disabled={busy}
        onClick={() => action.mutate({ action: "retry", id: j.id })}
        title="Retry encode"
        aria-label="Retry encode"
      >
        <RotateCcw className="h-3.5 w-3.5" />
      </Button>
    ) : null;

  return (
    <main className="flex w-full flex-col gap-4 p-4 pt-0">
      {jobs.isError && jobs.data && (
        <DataListRefreshError
          title="Failed to refresh encode jobs"
          onRetry={() => void jobs.refetch()}
        />
      )}
      <DataList<EncodeJob>
        savedViews="encodes"
        data={jobs.data?.items ?? []}
        getId={(j) => j.id}
        columns={COLUMNS}
        pageSize={50}
        totalCount={jobs.data?.total}
        onPaginationChange={URL_OWNS_PAGE}
        searchPlaceholder="Search or filter encodes…"
        searchMatch={searchMatch}
        loading={jobs.isPending}
        density="rich"
        facets={ENCODE_FACETS}
        groupings={ENCODE_GROUPINGS}
        defaultGroupId="group"
        collapseStorageKey="encodes"
        selectAllLabel="Select page"
        bulkActions={bulkActions}
        errorContent={
          jobs.isError && !jobs.data ? (
            <DataListEmpty
              icon={<TriangleAlert />}
              title="Encode jobs could not be loaded"
              description="The encode job request failed. Check that the backend is reachable."
              action={
                <Button variant="outline" size="sm" onClick={() => void jobs.refetch()}>
                  Retry
                </Button>
              }
            />
          ) : undefined
        }
        emptyIcon={<Film />}
        emptyTitle={
          tab === "active"
            ? "No active encodes"
            : tab === "history"
              ? "No encode history"
              : "No encodes yet"
        }
        emptyDescription="Scan the library to queue files that do not match the encode profile."
        toolbarTrailing={
          <>
            <Button
              size="default"
              variant="outline"
              className="text-xs"
              disabled={busy || !s?.enabled}
              title={
                s?.enabled
                  ? "Queue library files that do not match the encode profile"
                  : "Turn on Native or Hardware Encodes in Settings to scan"
              }
              onClick={() => action.mutate({ action: "scan" })}
            >
              {action.isPending && action.variables?.action === "scan" ? (
                <LoaderCircle className="mr-1 h-4 w-4 animate-spin" />
              ) : (
                <ScanLine className="mr-1 h-4 w-4" />
              )}
              Scan
            </Button>
            <Button
              size="default"
              variant="outline"
              className="text-xs"
              disabled={!s || busy}
              title={
                s?.paused
                  ? "Let queued encodes start again"
                  : "Stop new encodes from starting. Running encodes continue."
              }
              onClick={() => action.mutate({ action: s?.paused ? "resume" : "pause" })}
            >
              {s?.paused ? <Play className="mr-1 h-4 w-4" /> : <Pause className="mr-1 h-4 w-4" />}
              {s?.paused ? "Resume" : "Pause"}
            </Button>
          </>
        }
        rowActions={renderRowActions}
        mobileActions={mobileActions}
        mobileActionsTitle={jobTitle}
      />
    </main>
  );
}
