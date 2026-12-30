"use client";

import * as React from "react";
import { LoaderCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  ResponsiveDialog as Dialog,
  ResponsiveDialogContent as DialogContent,
  ResponsiveDialogDescription as DialogDescription,
  ResponsiveDialogHeader as DialogHeader,
  ResponsiveDialogTitle as DialogTitle,
} from "@/components/ui/responsive-dialog";
import { ReleaseRecovery } from "./release-recovery";
import { explainAcquisition } from "@/lib/api/gen/endpoints/torrents/torrents";
import type {
  AcquisitionExplanationEvent,
  AcquisitionExplanationRequest,
  AcquisitionExplanationResponse,
} from "@/lib/api/gen/models";
import { ApiError } from "@/lib/api/fetch";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { StatusPill } from "@/components/ui/status-pill";
import { explanationEventText, rejectionText } from "@/lib/acquisition-explanation";

type Report = AcquisitionExplanationResponse;

type Panel =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "cancelled" }
  | { kind: "error"; status: number; detail: string }
  | { kind: "report"; report: Report };

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function errorDetail(status: number, error: unknown): string {
  if (status === 422) return "This search cannot be explained";
  const detail = apiErrorDetail(error, "");
  if (detail) return detail;
  if (status === 404) return "Not found.";
  if (status === 429) return "explanation_in_progress";
  if (status === 504) return "explanation_timeout";
  return "explanation_failed";
}

/** What to explain: a search of a title, or one stored release (`indexer_result_id`). */
export type ExplanationTarget = Pick<
  AcquisitionExplanationRequest,
  "context" | "media_id" | "season_number" | "episode_number" | "query" | "indexer_result_id"
>;

export function AcquisitionExplanation({
  target,
  onFindReplacement,
  onRecovered,
  ...button
}: {
  target: ExplanationTarget;
  onFindReplacement?: () => void;
  onRecovered?: () => void;
} & ReportButton) {
  const { context, media_id, season_number, episode_number, indexer_result_id } = target;
  const recovery = (close?: () => void) => (
    <ReleaseRecovery
      key={JSON.stringify(target)}
      target={{ context, media_id, season_number, episode_number, indexer_result_id }}
      onRecovered={onRecovered}
      onFindReplacement={
        onFindReplacement
          ? () => {
              close?.();
              onFindReplacement();
            }
          : undefined
      }
    />
  );
  return (
    <div className="flex flex-wrap items-center gap-x-4">
      <ExplanationReport
        recovery={indexer_result_id ? recovery : undefined}
        {...button}
        description={
          target.indexer_result_id
            ? "This report scores the release again with the current rules. It does not search or download."
            : "This report runs a new search, so it can differ from the results in the Search dialog. It does not download."
        }
        load={(signal) =>
          explainAcquisition({ ...target, max_candidates: 50, max_events: 200 }, { signal })
        }
      />
      {!indexer_result_id ? recovery() : null}
    </div>
  );
}

type ReportButton = { label?: string; ariaLabel?: string };

/** The Diagnose button with its report. `load` gets the report from the server. */
export function ExplanationReport({
  description,
  recovery,
  load,
  label = "Diagnose",
  ariaLabel,
}: {
  description: string;
  recovery?: (close: () => void) => React.ReactNode;
  load: (signal: AbortSignal) => Promise<Report>;
} & ReportButton) {
  const [open, setOpen] = React.useState(false);
  const [panel, setPanel] = React.useState<Panel>({ kind: "idle" });
  const runId = React.useRef(0);
  const abortRef = React.useRef<AbortController | null>(null);

  const invalidate = React.useCallback(() => {
    runId.current += 1;
    abortRef.current?.abort();
    abortRef.current = null;
  }, []);

  React.useEffect(() => {
    return () => {
      runId.current += 1;
      abortRef.current?.abort();
    };
  }, []);

  async function start() {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const generation = ++runId.current;
    setPanel({ kind: "loading" });
    try {
      const report = await load(controller.signal);
      if (generation !== runId.current) return;
      if (controller.signal.aborted) {
        setPanel({ kind: "cancelled" });
        return;
      }
      if (!report) {
        setPanel({ kind: "error", status: 200, detail: "explanation_failed" });
        return;
      }
      setPanel({ kind: "report", report });
    } catch (error) {
      if (generation !== runId.current) return;
      if (controller.signal.aborted || isAbort(error)) {
        setPanel({ kind: "cancelled" });
        return;
      }
      if (error instanceof ApiError) {
        setPanel({
          kind: "error",
          status: error.status,
          detail: errorDetail(error.status, error),
        });
        return;
      }
      setPanel({ kind: "error", status: 0, detail: "explanation_failed" });
    }
  }

  function close() {
    invalidate();
    setPanel({ kind: "idle" });
    setOpen(false);
  }

  function cancel() {
    invalidate();
    setPanel({ kind: "cancelled" });
  }

  const loading = panel.kind === "loading";

  return (
    <>
      <Button
        variant="link"
        size="sm"
        className="self-start px-0 text-xs text-muted-foreground"
        disabled={loading}
        aria-label={ariaLabel}
        onClick={() => {
          setOpen(true);
          void start();
        }}
      >
        {label}
      </Button>
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : close())}>
        <DialogContent className="max-w-[95vw] sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Diagnose</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          <div role="status">
            {panel.kind === "loading" ? (
              <p className="flex items-center gap-2">
                <LoaderCircle className="animate-spin" />
                Loading. The limit is 180 seconds.
              </p>
            ) : null}
            {panel.kind === "cancelled" ? <p>Cancelled.</p> : null}
            {panel.kind === "error" ? (
              <p>
                Error {panel.status}. {panel.detail}
              </p>
            ) : null}
            {panel.kind === "report" ? <ReportBody report={panel.report} /> : null}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            {!loading ? recovery?.(close) : null}
            {loading ? (
              <Button type="button" variant="outline" onClick={cancel}>
                Cancel
              </Button>
            ) : (
              <Button type="button" variant="outline" onClick={() => void start()}>
                Run again
              </Button>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

function ReportBody({ report }: { report: Report }) {
  const accepted = report.candidates.filter((row) => row.outcome === "accepted").length;
  if (report.raw_count === 0) return <p className="text-sm">The search found no releases.</p>;
  return (
    <div className="flex max-h-[60vh] flex-col gap-3 overflow-y-auto">
      <p className="text-sm">
        {report.explained_count} of {report.raw_count} releases explained: {accepted} accepted,{" "}
        {report.explained_count - accepted} rejected.
        {report.trace_truncated ? " Some rule lists are too long and end early." : ""}
      </p>
      <ul className="flex flex-col gap-2">
        {report.candidates.map((row) => (
          <li
            key={row.candidate_id}
            className="flex min-w-0 flex-col gap-1 rounded-lg px-3 py-2 ring-1 ring-foreground/10"
          >
            <div className="flex min-w-0 items-start justify-between gap-2">
              <p className="min-w-0 text-sm font-medium break-words">{row.title}</p>
              <StatusPill
                status={row.outcome}
                label={row.outcome === "accepted" ? "Accepted" : "Rejected"}
                variant={row.outcome === "accepted" ? "default" : "destructive"}
              />
            </div>
            <p className="text-xs text-muted-foreground">
              {row.outcome === "accepted"
                ? `Rank ${row.rank}, score ${row.final_score}`
                : `${rejectionText(row.rejection_stage)} Score ${row.final_score}.`}
            </p>
            {row.indexer || row.match_basis ? (
              <p className="text-xs text-muted-foreground">
                {row.indexer || "Unknown source"}
                {row.match_basis === "id"
                  ? " · Media ID"
                  : row.match_basis === "title"
                    ? " · Title check"
                    : ""}
              </p>
            ) : null}
            {row.evidence ? (
              <p className="text-xs">
                {row.evidence.stage === "preflight"
                  ? "Before download"
                  : row.evidence.stage === "metadata"
                    ? "File list"
                    : "Final check"}{" "}
                · {new Date(row.evidence.observed_at).toLocaleString()} ·{" "}
                {row.evidence.category.replaceAll("_", " ")}
                {row.evidence.review ? " · Check title and year" : ""}
                {row.evidence.rejection
                  ? " · Blocked (" + row.evidence.rejection.replaceAll("_", " ") + ")"
                  : ""}
              </p>
            ) : null}
            <RuleList events={row.events} />
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">
        Created {new Date(report.generated_at).toLocaleString()}. The report starts after the
        removal of duplicates and of releases for other seasons or episodes.
      </p>
    </div>
  );
}

/** The rules that changed the score or removed the release. */
function RuleList({ events }: { events: AcquisitionExplanationEvent[] }) {
  const lines = events.flatMap((event) => explanationEventText(event) ?? []);
  if (lines.length === 0) return null;
  return (
    <ul className="flex flex-col gap-0.5 text-xs">
      {lines.map((line, index) => (
        <li key={`${index}-${line}`}>{line}</li>
      ))}
    </ul>
  );
}
