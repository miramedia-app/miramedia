"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, LoaderCircle } from "lucide-react";

import { DataList } from "@/components/data-list";
import type { ColumnDef } from "@/components/data-list";
import { StatCard } from "@/components/stats/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { MetaPill } from "@/components/ui/type-pill";
import { getDiagnosticsScheduler } from "@/lib/api/gen/endpoints/diagnostics/diagnostics";
import type {
  DiagnosticsScheduledTask,
  DiagnosticsScheduler,
  DiagnosticsWorkerHealth,
} from "@/lib/api/gen/models";
import {
  STATUS_ERROR_MESSAGE,
  SCHEDULER_HEALTH_NOTE,
  WORKER_HEALTH_NOT_PUBLISHED,
  WORKER_HEALTH_UNKNOWN_REPORT,
  humanizeCron,
  schedulerPollInterval,
  workerHealthStateText,
  workerRoleLabel,
} from "@/lib/status";
import { qk } from "@/lib/query-keys";

type SchedulerSnapshot = Omit<DiagnosticsScheduler, "worker_health"> & {
  worker_health?: DiagnosticsWorkerHealth | null;
};

function formatOwnerEpoch(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return String(value);
}

/** Show the server timestamp. Do not use this value to choose worker state. */
function formatObservedAt(value: string | null | undefined): string {
  if (value == null || value === "") return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString();
}

function WorkerHealthRows({ health }: { health: DiagnosticsWorkerHealth | null | undefined }) {
  const workers = health?.status === "ok" && Array.isArray(health.workers) ? health.workers : null;
  if (health == null || health.status !== "ok" || workers == null) {
    return <p className="text-sm break-words">{WORKER_HEALTH_UNKNOWN_REPORT}</p>;
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {health.published === false ? (
        <p className="text-sm break-words">{WORKER_HEALTH_NOT_PUBLISHED}</p>
      ) : null}
      <ul className="flex min-w-0 flex-col gap-2">
        {workers.map((worker) => (
          <li
            key={worker.role}
            className="flex min-w-0 flex-col gap-1 rounded-lg px-3 py-2 ring-1 ring-foreground/10"
          >
            <p className="text-sm font-medium">{workerRoleLabel(worker.role)}</p>
            <p className="text-sm break-words">{workerHealthStateText(worker)}</p>
            <p className="text-xs text-muted-foreground">
              Epoch {formatOwnerEpoch(worker.owner_epoch)}
            </p>
            <p className="text-xs text-muted-foreground">
              Observed {formatObservedAt(worker.observed_at)}
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function StatusSchedulerPanel({ enabled }: { enabled: boolean }) {
  const query = useQuery({
    queryKey: qk.diagnostics.scheduler(),
    enabled,
    refetchInterval: schedulerPollInterval(enabled),
    refetchIntervalInBackground: false,
    queryFn: ({ signal }) => getDiagnosticsScheduler({ signal }) as Promise<SchedulerSnapshot>,
  });

  const columns: ColumnDef<DiagnosticsScheduledTask>[] = [
    {
      id: "name",
      header: "Task",
      width: "minmax(0,1.4fr)",
      mobile: { role: "title" },
      render: (row) => <span className="text-sm font-medium capitalize">{row.display_name}</span>,
    },
    {
      id: "schedule",
      header: "Schedule",
      width: "minmax(0,1fr)",
      mobile: { role: "subtitle" },
      render: (row) => (
        <span className="text-sm text-muted-foreground" title={row.cron ?? undefined}>
          {humanizeCron(row.cron)}
        </span>
      ),
    },
    {
      id: "cron",
      header: "Cron",
      width: "140px",
      hideBelow: "lg",
      mono: true,
      mobile: { role: "hidden" },
      render: (row) => <span className="font-mono text-xs">{row.cron || "—"}</span>,
    },
    {
      id: "queued",
      header: "Queued",
      width: "80px",
      align: "end",
      mono: true,
      mobile: { role: "meta", order: 0 },
      render: (row) => (row.queued == null ? "—" : String(row.queued)),
    },
    {
      id: "broker",
      header: "Lane",
      width: "110px",
      hideBelow: "md",
      mobile: { role: "meta", order: 1 },
      render: (row) => <MetaPill>{row.broker}</MetaPill>,
    },
  ];

  const loadError = (
    <Alert variant="destructive">
      <AlertTitle>Failed to load scheduled tasks</AlertTitle>
      <AlertDescription className="flex items-center gap-2">
        {STATUS_ERROR_MESSAGE}
        <Button variant="outline" size="sm" onClick={() => query.refetch()}>
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  );

  if (query.isError) return loadError;

  if (query.isPending) {
    return (
      <div
        className="flex items-center gap-2 text-sm text-muted-foreground"
        role="status"
        aria-busy="true"
      >
        <LoaderCircle className="h-4 w-4 animate-spin" />
        Loading scheduled tasks…
      </div>
    );
  }

  const snap = query.data;
  if (snap == null) return loadError;

  return (
    <div className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-col gap-1">
        <p className="text-sm text-muted-foreground">{SCHEDULER_HEALTH_NOTE}</p>
        <p className="text-sm text-muted-foreground">
          Cron-scheduled background work. Interactive add-show / add-movie jobs are not listed.
          {!snap.schedules_loaded &&
            " Live schedule rows were unavailable; showing configured crons."}
        </p>
      </div>
      <section className="flex min-w-0 flex-col gap-2">
        <h2 className="text-sm font-medium">Worker health</h2>
        <WorkerHealthRows health={snap.worker_health} />
      </section>
      <section className="flex min-w-0 flex-col gap-2">
        <h2 className="text-sm font-medium">Queues</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <StatCard title="Background queue" footer="Waiting messages">
            {snap.queue_background == null ? "—" : snap.queue_background}
          </StatCard>
          <StatCard title="Interactive queue" footer="Waiting messages">
            {snap.queue_interactive == null ? "—" : snap.queue_interactive}
          </StatCard>
        </div>
      </section>
      <section className="flex min-w-0 flex-col gap-2">
        <h2 className="text-sm font-medium">Registered schedules</h2>
        <DataList<DiagnosticsScheduledTask>
          data={snap.tasks}
          getId={(row) => row.task_name}
          columns={columns}
          disableSelection
          urlSync={false}
          pageSize={0}
          searchPlaceholder="Search tasks…"
          searchMatch={(row, q) =>
            row.display_name.toLowerCase().includes(q.toLowerCase()) ||
            row.task_name.toLowerCase().includes(q.toLowerCase())
          }
          emptyIcon={<Clock />}
          emptyTitle="No scheduled tasks"
          emptyDescription="The scheduler catalog is empty."
        />
      </section>
    </div>
  );
}
