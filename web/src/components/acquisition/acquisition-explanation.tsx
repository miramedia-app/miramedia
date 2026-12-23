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
import { explainAcquisition } from "@/lib/api/gen/endpoints/torrents/torrents";
import type {
  AcquisitionExplanationRequest,
  AcquisitionExplanationResponse,
} from "@/lib/api/gen/models";
import { ApiError } from "@/lib/api/fetch";
import { apiErrorDetail } from "@/lib/api/error-detail";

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

function reportLabel(report: Report): "empty" | "partial_or_truncated" | "rejected" | "accepted" {
  if (report.raw_count === 0) return "empty";
  if (report.omitted_count > 0 || report.trace_truncated) return "partial_or_truncated";
  if (report.candidates.every((row) => row.outcome === "rejected")) return "rejected";
  return "accepted";
}

/** The search to explain: a movie, a show season, or one show episode. */
export type ExplanationTarget = Pick<
  AcquisitionExplanationRequest,
  "context" | "media_id" | "season_number" | "episode_number"
>;

export function AcquisitionExplanation({ target }: { target: ExplanationTarget }) {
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
      const report = await explainAcquisition(
        {
          ...target,
          max_candidates: 50,
          max_events: 200,
        },
        { signal: controller.signal },
      );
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
        onClick={() => {
          setOpen(true);
          void start();
        }}
      >
        Diagnose
      </Button>
      <Dialog open={open} onOpenChange={(next) => (next ? setOpen(true) : close())}>
        <DialogContent className="max-w-[95vw] sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Diagnose</DialogTitle>
            <DialogDescription>
              This report is this request. It is not the Search dialog. This action does not
              download.
            </DialogDescription>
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
          <div className="flex gap-2">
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
  const label = reportLabel(report);
  return (
    <div>
      <p>{label}</p>
      <p>Scope {report.scope}</p>
      <p>
        Counts {report.raw_count} raw, {report.explained_count} explained, {report.omitted_count}{" "}
        omitted.
      </p>
      <p>Freshness {report.generated_at}</p>
      <ul>
        {report.outside_scope.map((item) => (
          <li key={item.stage}>{item.stage}</li>
        ))}
      </ul>
      {label === "partial_or_truncated" ? (
        <p>
          Omitted {report.omitted_count}. Truncated {String(report.trace_truncated)}.
        </p>
      ) : null}
      <ul>
        {report.candidates.map((row) => (
          <li key={row.candidate_id}>
            <p>{row.title}</p>
            {row.outcome === "rejected" ? (
              <p>
                Rejected {row.rejection_stage}. Score {row.final_score}.
              </p>
            ) : (
              <p>
                Accepted rank {row.rank}. Score {row.final_score}.
              </p>
            )}
            {row.trace_truncated ? <p>Trace truncated.</p> : null}
            {row.outcome === "accepted" ? (
              <ul>
                {row.events.map((event, index) => (
                  <li key={`${event.kind}-${index}`}>Event {event.kind}</li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}
