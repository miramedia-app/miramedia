"use client";

import { useState } from "react";
import { toast } from "sonner";
import { reviewIndexerBaseline } from "@/lib/api/gen/endpoints/indexers/indexers";
import { Button } from "@/components/ui/button";
import { StatusPill } from "@/components/ui/status-pill";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
} from "@/components/ui/responsive-dialog";
import type { ReadReport, SiteHealthRead } from "@/lib/api/gen/models";
import { siteHealthGroup, siteRateLimit, type Site } from "@/lib/indexers";

const reasons = new Map(
  Object.entries({
    authentication: "Sign in again",
    api_error: "API error",
    denied: "Access denied",
    challenge: "Challenge",
    rate_limit: "Rate limit",
    upstream: "Server error",
    http_error: "HTTP error",
    transport: "Offline",
    timeout: "Timed out",
    unsafe_redirect: "Bad redirect",
    too_large: "Too large",
    drift: "Layout change",
    review: "Invalid rows",
    empty: "No matches",
    results: "Healthy",
    tested: "Test passed",
  }),
);
const reason = (value: string | null) => reasons.get(value ?? "") ?? "Check failed";

function label(row: SiteHealthRead) {
  if (row.review_id) return "Review parser";
  if (row.mismatch_count >= 2 && ["drift", "review"].includes(row.last_reason ?? ""))
    return "Review";
  return reason(row.last_reason);
}

function when(value?: string | null) {
  if (!value || !Number.isFinite(Date.parse(value))) return "None";
  const date = new Date(value);
  if (date.getUTCFullYear() === 9999) return "Paused for review";
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function IndexerHealthButton({
  site,
  onOpen,
}: {
  site: Site;
  onOpen: (site: Site) => void;
}) {
  const group = siteHealthGroup(site);
  const relevant =
    site.health?.find((row) => row.consecutive_failures > 0) ??
    site.health?.find((row) => row.last_reason);
  const text =
    siteRateLimit(site) > Date.now() ? "Rate limit" : relevant ? label(relevant) : group.label;
  return (
    <button
      type="button"
      className="cursor-pointer rounded-md focus-visible:ring-2 focus-visible:ring-ring coarse:min-h-11"
      aria-label={`Check details for ${site.name}, ${text}`}
      onClick={(event) => {
        event.stopPropagation();
        onOpen(site);
      }}
    >
      <StatusPill status={group.key} label={text} title="Check details" />
    </button>
  );
}

function Report({ report }: { report: ReadReport }) {
  const invalid = report.rows - report.accepted;
  const container = report.container === "rss" ? "RSS channel" : report.container;
  return (
    <div className="space-y-1 text-sm">
      <p>
        Connected → {container} {report.status === "drift" ? "missing" : "found"}
        {report.status !== "drift" && report.container !== "capabilities" && (
          <>
            {" "}
            → {report.rows} {report.rows === 1 ? "row" : "rows"} → {report.accepted} valid
            {invalid > 0 && ` → ${invalid} invalid`}
          </>
        )}
      </p>
      {!!report.missing?.length && (
        <p className="text-warning">Missing or invalid fields · {report.missing.join(", ")}</p>
      )}
      {!!report.modes?.length && <p>Search modes · {report.modes.join(", ")}</p>}
      {!!report.categories?.length && <p>Categories · {report.categories.join(", ")}</p>}
    </div>
  );
}

function OperationDetails({
  row,
  siteId,
  onUpdated,
}: {
  row: SiteHealthRead;
  siteId: string;
  onUpdated: () => void;
}) {
  const [saving, setSaving] = useState(false);
  async function acceptRevision() {
    if (!row.review_id || saving) return;
    setSaving(true);
    try {
      await reviewIndexerBaseline(siteId, { operation: row.operation, review_id: row.review_id });
      toast.success("Parser revision accepted.");
    } catch {
      toast.error("Could not save this review. Check the latest response and try again.");
    } finally {
      setSaving(false);
      onUpdated();
    }
  }
  const hold = Date.parse(row.next_allowed_at ?? "") > Date.now();
  const failed = row.consecutive_failures > 0;
  const structural = ["review", "drift"].includes(row.last_reason ?? "");
  return (
    <section className="grid gap-3 rounded-lg border p-4 text-sm">
      <div className="flex items-center justify-between gap-3">
        <h3 className="font-semibold">
          {row.operation === "latest" ? "Latest releases" : "Search"}
        </h3>
        <StatusPill status={failed ? "failed" : "healthy"} label={label(row)} />
      </div>
      {row.last_reason === "authentication" && <p>Sign in again or update the API key in Edit.</p>}
      {["challenge", "denied"].includes(row.last_reason ?? "") && (
        <p>Use an API, RSS feed or sign-in method that the provider supports.</p>
      )}
      {row.mismatch_count >= 2 && structural && (
        <p>Two separate checks found an incompatible response. Review the parser.</p>
      )}
      {row.review_id && (
        <p>
          Parser revision {row.report?.parser_revision} returned valid rows. Compare them with the
          last working response before you accept this revision.
        </p>
      )}
      {row.report && (!failed || structural) && <Report report={row.report} />}
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 [&_dd]:text-end [&_dt]:text-muted-foreground">
        <dt>Last valid response</dt>
        <dd>{when(row.last_valid_at)}</dd>
        <dt>Last valid empty result</dt>
        <dd>{when(row.last_empty_at)}</dd>
        {row.operation === "search" && (
          <>
            <dt>Last successful test</dt>
            <dd>{when(row.last_test_success_at)}</dd>
          </>
        )}
        {row.first_failure_at && (
          <>
            <dt>First failure</dt>
            <dd>{when(row.first_failure_at)}</dd>
          </>
        )}
        <dt>Next eligible time</dt>
        <dd>{hold ? when(row.next_allowed_at) : "Now"}</dd>
        {row.recovered_at && (
          <>
            <dt>Recovered</dt>
            <dd>
              {when(row.recovered_at)} · {reason(row.previous_reason)}
            </dd>
          </>
        )}
      </dl>
      {row.baseline && (
        <details className="border-t pt-2">
          <summary className="cursor-pointer py-1 font-medium coarse:min-h-11">
            Compare responses
          </summary>
          <div className="mt-2 grid gap-2 text-muted-foreground">
            <p>
              Expected {row.baseline.container === "rss" ? "RSS channel" : row.baseline.container} ·
              Parser revision {row.baseline.parser_revision ?? 1}
            </p>
            <Report report={row.baseline} />
            {row.review_id && (
              <Button size="sm" variant="outline" onClick={acceptRevision} disabled={saving}>
                {saving ? "Saving…" : "Accept revision"}
              </Button>
            )}
          </div>
        </details>
      )}
    </section>
  );
}

export function IndexerCheckDetails({
  site,
  onClose,
  onTest,
  onUpdated,
  testing,
}: {
  site: Site;
  onClose: () => void;
  onTest: (site: Site) => void;
  onUpdated: () => void;
  testing: boolean;
}) {
  const until = siteRateLimit(site);
  const held = until > Date.now();
  return (
    <ResponsiveDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <ResponsiveDialogContent className="sm:max-w-[550px]">
        <ResponsiveDialogHeader>
          <ResponsiveDialogTitle>Indexer checks · {site.name}</ResponsiveDialogTitle>
          <ResponsiveDialogDescription>
            Last live match · {when(site.last_success_at)}
          </ResponsiveDialogDescription>
        </ResponsiveDialogHeader>
        <div className="grid min-w-0 gap-3 overflow-y-auto">
          {site.health
            ?.filter((row) => row.last_reason)
            .map((row) => (
              <OperationDetails
                key={row.operation}
                row={row}
                siteId={site.id}
                onUpdated={onUpdated}
              />
            ))}
          {!site.health?.some((row) => row.last_reason) && (
            <p className="text-sm">No checks recorded yet.</p>
          )}
          {held && (
            <p className="text-sm text-muted-foreground">
              Tests paused until {when(new Date(until).toISOString())}.
            </p>
          )}
        </div>
        <ResponsiveDialogFooter>
          <Button variant="outline" onClick={onClose}>
            Close
          </Button>
          <Button disabled={testing || held} onClick={() => onTest(site)}>
            {testing ? "Testing…" : "Test connection"}
          </Button>
        </ResponsiveDialogFooter>
      </ResponsiveDialogContent>
    </ResponsiveDialog>
  );
}
