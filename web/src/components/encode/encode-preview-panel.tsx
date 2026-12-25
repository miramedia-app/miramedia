"use client";

import * as React from "react";
import { Download, Eye } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { statusVariant } from "@/components/ui/status-pill";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  ENCODE_PREVIEW_EXPIRED_ID,
  ENCODE_PREVIEW_ITEMS_HEADING_ID,
  ENCODE_PREVIEW_PAGE_SIZE,
  ENCODE_PREVIEW_PANEL_TITLE_ID,
  EncodePreviewDecisionList,
  formatPreviewInstant,
  previewCaveatLabel,
} from "@/components/encode/encode-preview-decision-details";
import {
  PreviewStoreUnavailableError,
  useEncodePreview,
  type EncodePreviewHeader,
  type EncodePreviewItemsPage,
} from "@/hooks/use-encode-preview";
import { getExportEncodePreviewUrl } from "@/lib/api/gen/endpoints/encode/encode";
import type { PreflightPolicy } from "@/lib/api/gen/models";
import { downloadFile } from "@/lib/download-file";

function statusLabel(header: EncodePreviewHeader): string {
  if (header.wrapper_status === "expired") return "Expired";
  if (header.wrapper_status === "failed") return "Failed";
  if (header.wrapper_status === "queued") return "Queued";
  if (header.wrapper_status === "running") return "Running";
  if (header.engine_status === "completed") return "Completed";
  if (header.engine_status === "cancelled") return "Cancelled";
  return "Unknown";
}

function coverageNotice(header: EncodePreviewHeader): string | null {
  if (!header.truncated) return null;
  const evaluated = `It evaluated ${header.processed_count} files. Other library files may not have been evaluated.`;
  const reason = header.truncation_reason;
  if (reason === "file_cap") {
    return `This preview stopped at the file limit (${header.limit_files} files). ${evaluated}`;
  }
  if (reason === "time_cap") {
    return `This preview stopped at the time limit (${header.time_budget_seconds}s). ${evaluated}`;
  }
  return `This preview has limited library coverage. ${evaluated}`;
}

function PolicyBlock({ policy }: { policy: PreflightPolicy }) {
  const rows: [string, string | number | boolean][] = [
    ["Target video codec", policy.target_video_codec],
    ["Target audio codec", policy.target_audio_codec],
    ["Target container", policy.target_container],
    ["Max height", policy.max_height],
    ["Re-encode HDR", policy.reencode_hdr],
    ["Max concurrent", policy.max_concurrent],
    ["Window start", policy.window_start],
    ["Window end", policy.window_end],
    ["Scan interval (hours)", policy.scan_interval_hours],
    ["Replace only if smaller", policy.replace_only_if_smaller],
    ["CRF", policy.crf],
    ["Preset", policy.preset],
  ];
  return (
    <dl className="grid gap-2 sm:grid-cols-2">
      {rows.map(([label, value]) => (
        <div key={label}>
          <dt className="text-xs text-muted-foreground">{label}</dt>
          <dd className="text-sm font-medium">{String(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function EncodePreviewPanel() {
  const {
    list,
    preview,
    items,
    resolvedId,
    setSelectedId,
    storageUnavailable,
    hasKnownActive,
    launch,
    cancel,
    itemPage,
    itemPageCount,
    setItemPage,
  } = useEncodePreview();

  const header = preview.data;
  const coverage = header ? coverageNotice(header) : null;
  const launchDisabled = launch.isPending || hasKnownActive || list.isPending;
  const requestedOffset = (itemPage - 1) * ENCODE_PREVIEW_PAGE_SIZE;
  const requestedPage =
    resolvedId &&
    items.data &&
    items.data.preview_id === resolvedId &&
    items.data.offset === requestedOffset &&
    items.data.limit === ENCODE_PREVIEW_PAGE_SIZE
      ? items.data
      : null;
  const storeDown = storageUnavailable || items.error instanceof PreviewStoreUnavailableError;
  const itemsError = Boolean(items.isError && !storeDown);
  const pageForList = requestedPage && itemPage <= itemPageCount ? requestedPage : null;

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle id={ENCODE_PREVIEW_PANEL_TITLE_ID} tabIndex={-1}>
          Encode Preview
        </CardTitle>
        <Button disabled={launchDisabled} onClick={() => launch.mutate()}>
          <Eye />
          <span className="max-lg:sr-only">Preview encodes</span>
        </Button>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-sm text-muted-foreground">
          Native encoding can stay off. This action does not encode, scan the queue, or change
          settings.
        </p>

        {storageUnavailable && (
          <p role="alert" className="text-sm text-destructive">
            The preview store did not answer. Reload this page or try again later.
          </p>
        )}

        {launch.isError && (
          <p role="alert" className="text-sm break-words text-destructive">
            {launch.error.message}
          </p>
        )}

        {list.isError && !storageUnavailable && (
          <p role="alert" className="text-sm text-destructive">
            Failed to load saved previews.{" "}
            <Button variant="outline" size="sm" onClick={() => list.refetch()}>
              Retry
            </Button>
          </p>
        )}

        {(list.data?.length ?? 0) > 1 && (
          <div className="flex flex-wrap gap-2">
            {list.data!.map((row) => (
              <Button
                key={row.preview_id}
                size="sm"
                variant={row.preview_id === resolvedId ? "default" : "outline"}
                onClick={() => setSelectedId(row.preview_id)}
              >
                {formatPreviewInstant(row.created_at)}
              </Button>
            ))}
          </div>
        )}

        {preview.isError && !storageUnavailable && (
          <p role="alert" className="text-sm text-destructive">
            Failed to load preview status.{" "}
            <Button variant="outline" size="sm" onClick={() => preview.refetch()}>
              Retry
            </Button>
          </p>
        )}

        {header && (
          <section className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={statusVariant(statusLabel(header))}>{statusLabel(header)}</Badge>
              {header.cancel_state === "acknowledged" && (
                <Badge variant="outline">Cancel requested</Badge>
              )}
              {header.cancel_state === "too_late" && (
                <Badge variant="outline">Completed before cancel took effect</Badge>
              )}
              {header.cancel_state === "lost" && (
                <Badge variant="destructive">Cancel lost (owner stopped)</Badge>
              )}
            </div>

            {(header.wrapper_status === "queued" || header.wrapper_status === "running") && (
              <p className="text-sm">
                Processed {header.processed_count} of {header.limit_files} files · time budget{" "}
                {header.time_budget_seconds}s · cancel: {header.cancel_state}
              </p>
            )}

            {!header.policy && (header.wrapper_status === "queued" || !header.started_at) && (
              <p className="text-sm text-muted-foreground">
                The policy snapshot is captured when the preview starts.
              </p>
            )}

            {header.policy && header.started_at && (
              <>
                <PolicyBlock policy={header.policy} />
                <p className="text-sm text-muted-foreground">
                  This preview used encode settings and library state from{" "}
                  {formatPreviewInstant(header.started_at)}. Changes after that time can make this
                  report inaccurate. This preview does not detect those changes exactly.
                </p>
              </>
            )}

            {header.cancel_state === "acknowledged" && (
              <p className="text-sm text-muted-foreground">
                Cancel requested. The current file probe still runs. This preview does not stop that
                probe.
              </p>
            )}

            {header.wrapper_status === "expired" && (
              <p className="text-sm text-muted-foreground">
                This report was removed after retention. Header and caveats remain; file rows are
                gone.
              </p>
            )}

            {header.wrapper_status === "failed" &&
              (header.failure_reason === "restart_exhausted" ||
                header.failure_reason === "owner_lost_during_cancel") && (
                <p className="text-sm text-destructive">
                  The preview stopped and did not encode.
                  {header.failure_reason === "owner_lost_during_cancel"
                    ? " Cancellation was not confirmed before the worker stopped."
                    : " Restart budget was exhausted."}
                </p>
              )}

            <div className="text-sm">
              <p className="font-medium">
                Files the frozen policy would encode: {header.counts.would_encode}
              </p>
              <p className="text-muted-foreground">
                This number is not an output size and not a job count.
                {!header.counts_complete && " Counts are still incomplete."}
              </p>
              {coverage && <p className="text-muted-foreground">{coverage}</p>}
            </div>

            {header.caveats.length > 0 && (
              <ul className="list-disc pl-5 text-sm text-muted-foreground">
                {header.caveats.map((c) => (
                  <li key={c}>{previewCaveatLabel(c)}</li>
                ))}
              </ul>
            )}

            {header.wrapper_status === "running" &&
              header.processed_count > 0 &&
              !header.counts_complete && (
                <p className="text-sm text-muted-foreground">
                  Partial results (counts incomplete).
                </p>
              )}

            <PreviewItemsChrome
              header={header}
              page={pageForList}
              itemsError={itemsError}
              storeDown={storeDown}
              itemPage={itemPage}
              itemPageCount={itemPageCount}
              setItemPage={setItemPage}
              onRetry={() => {
                void items.refetch();
              }}
            />
          </section>
        )}

        <EncodePreviewDecisionList
          previewId={resolvedId}
          offset={requestedOffset}
          page={pageForList}
          header={header ?? null}
          itemsError={itemsError}
          storageUnavailable={storeDown}
        />

        {header && isCancellable(header) && resolvedId && (
          <Button
            variant="outline"
            disabled={cancel.isPending}
            onClick={() => cancel.mutate(resolvedId)}
          >
            Request cancel
          </Button>
        )}
        {header && cancel.isError && (
          <p role="alert" className="text-sm text-destructive">
            {cancel.error.message}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

function isCancellable(header: EncodePreviewHeader): boolean {
  return header.wrapper_status === "queued" || header.wrapper_status === "running";
}

function ExportButton({ previewId }: { previewId: string }) {
  const [exporting, setExporting] = React.useState(false);
  async function exportCsv() {
    setExporting(true);
    try {
      await downloadFile(
        getExportEncodePreviewUrl(previewId),
        `miramedia-encode-preview-${previewId}.csv`,
      );
    } catch {
      toast.error("Export failed");
    } finally {
      setExporting(false);
    }
  }
  return (
    <Button variant="outline" disabled={exporting} onClick={() => void exportCsv()}>
      <Download />
      Export CSV
    </Button>
  );
}

function PreviewItemsChrome({
  header,
  page,
  itemsError,
  storeDown,
  itemPage,
  itemPageCount,
  setItemPage,
  onRetry,
}: {
  header: EncodePreviewHeader;
  page: EncodePreviewItemsPage | null;
  itemsError: boolean;
  storeDown: boolean;
  itemPage: number;
  itemPageCount: number;
  setItemPage: (page: number) => void;
  onRetry: () => void;
}) {
  if (header.wrapper_status === "expired") {
    return (
      <p id={ENCODE_PREVIEW_EXPIRED_ID} tabIndex={-1} className="text-sm text-muted-foreground">
        No item rows remain after expiry.
      </p>
    );
  }
  if (itemsError && !storeDown) {
    return (
      <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
        <span>Failed to load evaluated files.</span>
        <Button variant="outline" onClick={onRetry}>
          Retry
        </Button>
      </p>
    );
  }
  const waiting = header.processed_count > 0 || header.terminal;
  if (!page || itemPage > itemPageCount) {
    if (!waiting || storeDown) return null;
    return <p className="text-sm text-muted-foreground">Loading evaluated files.</p>;
  }
  return (
    <div className="min-w-0 space-y-2">
      <h3 id={ENCODE_PREVIEW_ITEMS_HEADING_ID} tabIndex={-1} className="text-sm font-semibold">
        Evaluated files ({page.total})
      </h3>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          disabled={itemPage <= 1}
          onClick={() => setItemPage(itemPage - 1)}
        >
          Previous
        </Button>
        <p className="text-sm text-muted-foreground">
          Page {itemPage} of {itemPageCount}
        </p>
        <Button
          variant="outline"
          disabled={itemPage >= itemPageCount}
          onClick={() => setItemPage(itemPage + 1)}
        >
          Next
        </Button>
        {header.terminal && header.engine_status && <ExportButton previewId={header.preview_id} />}
      </div>
    </div>
  );
}
