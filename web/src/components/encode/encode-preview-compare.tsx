"use client";

import * as React from "react";
import {
  COMPARE_COPY,
  COMPARE_LIMITS,
  comparisonSentences,
  previewReportSelectable,
  previewStatusLabel,
  type CompareJson,
  type ComparePreviewHeader,
  type StoredPreviewComparison,
} from "@/lib/encode-preview-compare";
import {
  formatPreviewInstant,
  previewCaveatLabel,
} from "@/components/encode/encode-preview-decision-details";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useEncodePreviewCompare, type CompareVisible } from "@/hooks/use-encode-preview-compare";

const TALLY_LABELS = [
  ["stored_facts_differ", "Stored facts differ"],
  ["observed_only_on_left", "Observed only on the left report"],
  ["observed_only_on_right", "Observed only on the right report"],
  ["stored_facts_equal", "Stored facts equal"],
  ["duplicate_identity", "Stored more than once"],
] as const;

function shownComparison(visible: CompareVisible): StoredPreviewComparison | null {
  if (visible.phase === "ready" || visible.phase === "cancelled" || visible.phase === "error") {
    return visible.comparison;
  }
  return null;
}

function rowClassSentence(
  rowClass: StoredPreviewComparison["rows"][number]["class"],
): string | null {
  if (rowClass === "duplicate_identity") return COMPARE_COPY.duplicate_identity;
  if (rowClass === "observed_only_on_left") return COMPARE_COPY.observed_only_on_left;
  if (rowClass === "observed_only_on_right") return COMPARE_COPY.observed_only_on_right;
  return null;
}

export function EncodePreviewCompare() {
  const compare = useEncodePreviewCompare();
  const visible = compare.visible;
  const comparison = shownComparison(visible);
  const [page, setPage] = React.useState(1);
  const [pageSignature, setPageSignature] = React.useState("");
  const signature = comparison
    ? `${comparison.outcome}:${comparison.rows.map((row) => `${row.class}:${row.identity.file_id}`).join("|")}`
    : "";
  if (pageSignature !== signature) {
    setPageSignature(signature);
    setPage(1);
  }

  const sentences = comparison
    ? comparisonSentences(
        comparison,
        visible.phase === "ready" && visible.left && visible.right
          ? {
              leftCounts: visible.left.counts,
              rightCounts: visible.right.counts,
              staleLabels: staleLabels(visible.left, visible.right),
            }
          : null,
      )
    : [];
  const pageCount = comparison
    ? Math.max(1, Math.ceil(comparison.rows.length / COMPARE_LIMITS.displayPageSize))
    : 1;
  const safePage = Math.min(page, pageCount);
  const pageRows = comparison
    ? comparison.rows.slice(
        (safePage - 1) * COMPARE_LIMITS.displayPageSize,
        safePage * COMPARE_LIMITS.displayPageSize,
      )
    : [];

  return (
    <Card className="min-w-0">
      <CardHeader>
        <CardTitle>Compare Stored Reports</CardTitle>
      </CardHeader>
      <CardContent className="min-w-0 space-y-4">
        <Alert role="note">
          <AlertDescription>{COMPARE_COPY.always}</AlertDescription>
        </Alert>

        {compare.listIncomplete && <p className="text-sm">{COMPARE_COPY.list_incomplete}</p>}
        {compare.listError && (
          <Alert>
            <AlertDescription>{COMPARE_COPY[compare.listError.outcome]}</AlertDescription>
          </Alert>
        )}
        <Button variant="outline" disabled={compare.listFetching} onClick={compare.reloadList}>
          Reload saved reports
        </Button>

        <div className="grid min-w-0 gap-3 lg:grid-cols-2">
          <ReportSelect
            label="First report"
            value={compare.firstId}
            headers={compare.headers.filter((row) => row.preview_id !== compare.secondId)}
            onChange={compare.setFirstId}
          />
          <ReportSelect
            label="Second report"
            value={compare.secondId}
            headers={compare.headers.filter((row) => row.preview_id !== compare.firstId)}
            onChange={compare.setSecondId}
          />
        </div>

        <div className="flex flex-wrap gap-2">
          <Button variant="outline" disabled={!compare.canSwap} onClick={compare.swap}>
            Swap left and right
          </Button>
          <Button variant="outline" disabled={!compare.fetching} onClick={compare.cancel}>
            Cancel
          </Button>
          <Button
            variant="outline"
            disabled={!compare.listAllowsCompare || !compare.queryKey || compare.fetching}
            onClick={compare.retry}
          >
            Retry
          </Button>
        </div>

        {(compare.listLoading || visible.phase === "loading") && (
          <p className="text-sm text-muted-foreground">Loading stored reports.</p>
        )}
        {visible.phase === "idle" && !compare.listLoading && !compare.listIncomplete && (
          <p className="text-sm text-muted-foreground">Select two stored reports.</p>
        )}

        {comparison && visible.phase !== "loading" && (
          <ComparisonBody
            visible={visible}
            comparison={comparison}
            sentences={sentences}
            pageRows={pageRows}
            page={safePage}
            pageCount={pageCount}
            onPrevious={() => setPage((current) => Math.max(1, current - 1))}
            onNext={() => setPage((current) => Math.min(pageCount, current + 1))}
          />
        )}
      </CardContent>
    </Card>
  );
}

function staleLabels(left: ComparePreviewHeader, right: ComparePreviewHeader): string[] {
  const label = previewCaveatLabel("may_be_stale");
  const labels: string[] = [];
  if (left.caveats.includes("may_be_stale")) labels.push(label);
  if (right.caveats.includes("may_be_stale")) labels.push(label);
  return labels;
}

function ReportSelect({
  label,
  value,
  headers,
  onChange,
}: {
  label: string;
  value: string | null;
  headers: ComparePreviewHeader[];
  onChange: (id: string) => void;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-sm">
      <span>{label}</span>
      {/* Base UI clears a selection whose item leaves the list (a failed reload empties it).
          Stay controlled and ignore that reset so a later reload restores the comparison. */}
      <Select
        value={value}
        onValueChange={(id) => {
          if (id) onChange(id);
        }}
      >
        <SelectTrigger className="w-full max-w-full min-w-0 whitespace-normal">
          <SelectValue placeholder="Select a stored report" />
        </SelectTrigger>
        <SelectContent>
          {headers.map((row) => (
            <SelectItem
              key={row.preview_id}
              value={row.preview_id}
              disabled={!previewReportSelectable(row)}
              className="coarse:min-h-11"
            >
              {previewStatusLabel(row)} {formatPreviewInstant(row.created_at)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </label>
  );
}

function ComparisonBody({
  visible,
  comparison,
  sentences,
  pageRows,
  page,
  pageCount,
  onPrevious,
  onNext,
}: {
  visible: CompareVisible;
  comparison: StoredPreviewComparison;
  sentences: string[];
  pageRows: StoredPreviewComparison["rows"];
  page: number;
  pageCount: number;
  onPrevious: () => void;
  onNext: () => void;
}) {
  const known = comparison.outcome === "stored_rows_complete" && comparison.tallies != null;
  return (
    <div className="min-w-0 space-y-3">
      {visible.phase === "ready" && visible.left && visible.right && (
        <div className="grid min-w-0 gap-2 lg:grid-cols-2">
          <p className="min-w-0 text-sm break-all">
            Left report: {previewStatusLabel(visible.left)}{" "}
            {formatPreviewInstant(visible.left.created_at)}
          </p>
          <p className="min-w-0 text-sm break-all">
            Right report: {previewStatusLabel(visible.right)}{" "}
            {formatPreviewInstant(visible.right.created_at)}
          </p>
        </div>
      )}
      {known ? (
        sentences.map((sentence, index) => (
          <p key={`${index}:${sentence}`} className="text-sm">
            {sentence}
          </p>
        ))
      ) : (
        <Alert>
          <AlertDescription>{sentences[0]}</AlertDescription>
        </Alert>
      )}
      {known && comparison.policy_field_diffs && comparison.policy_field_diffs.length > 0 && (
        <ul className="min-w-0 space-y-1 text-sm">
          {comparison.policy_field_diffs.map((diff) => (
            <li key={diff.path} className="break-all">
              Frozen policy field {diff.path}: left {formatStoredCompareValue(diff.path, diff.left)}
              , right {formatStoredCompareValue(diff.path, diff.right)}.
            </li>
          ))}
        </ul>
      )}
      {known && comparison.tallies && (
        <dl className="grid min-w-0 gap-2 lg:grid-cols-2">
          {TALLY_LABELS.map(([key, label]) => (
            <div key={key} className="min-w-0">
              <dt className="text-xs text-muted-foreground">{label}</dt>
              <dd className="text-sm tabular-nums">{comparison.tallies?.[key]}</dd>
            </div>
          ))}
        </dl>
      )}
      {known && pageRows.length > 0 && (
        <div className="min-w-0 space-y-3">
          <ul className="min-w-0 space-y-3">
            {pageRows.map((row) => (
              <li
                key={`${row.class}:${row.identity.kind}:${row.identity.file_id}`}
                className="min-w-0 space-y-1"
              >
                <p className="text-sm break-all">
                  {row.identity.kind} {row.identity.file_id}
                </p>
                {rowClassSentence(row.class) && (
                  <p className="text-sm">{rowClassSentence(row.class)}</p>
                )}
                {row.field_diffs.map((diff) => (
                  <p key={diff.path} className="text-sm break-all">
                    {diff.path}: left {formatStoredCompareValue(diff.path, diff.left)}, right{" "}
                    {formatStoredCompareValue(diff.path, diff.right)}
                  </p>
                ))}
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap items-center gap-2">
            <Button variant="outline" disabled={page <= 1} onClick={onPrevious}>
              Previous
            </Button>
            <p className="text-sm text-muted-foreground">
              Page {page} of {pageCount}
            </p>
            <Button variant="outline" disabled={page >= pageCount} onClick={onNext}>
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

export function formatStoredCompareValue(path: string, value: CompareJson): string {
  if (path === "caveats") return formatCaveatValue(value);
  if (value == null) {
    if (path === "probed" || path === "track_changes") return "Not recorded";
    return "Unknown";
  }
  if (Array.isArray(value)) {
    return value.map((entry) => formatStoredCompareValue(path, entry)).join(", ");
  }
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, child]) => `${key} ${formatStoredCompareValue(`${path}.${key}`, child)}`)
      .join(", ");
  }
  return String(value);
}

function formatCaveatValue(value: CompareJson): string {
  if (Array.isArray(value)) return value.map((entry) => formatCaveatToken(entry)).join(", ");
  return formatCaveatToken(value);
}

function formatCaveatToken(value: CompareJson): string {
  if (typeof value === "string") return previewCaveatLabel(value);
  if (value == null) return "Unknown";
  return String(value);
}
