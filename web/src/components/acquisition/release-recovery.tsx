"use client";

import * as React from "react";
import { Button } from "@/components/ui/button";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
} from "@/components/ui/responsive-dialog";
import { ApiError } from "@/lib/api/fetch";
import {
  executeRecovery,
  previewRecovery,
  reviewRecovery,
} from "@/lib/api/gen/endpoints/torrents/torrents";
import type { AcquisitionReview, RecoveryPreview, RecoveryTarget } from "@/lib/api/gen/models";

const choices = {
  retry_import: "Retry import",
  check_client: "Check client",
  check_storage: "Check storage",
  find_another_release: "Find another release",
  wait_for_metadata: "Wait for metadata",
} as const;

type Panel =
  | { kind: "closed" | "loading" }
  | { kind: "preview"; preview: RecoveryPreview; approval?: AcquisitionReview }
  | { kind: "done" | "error"; message: string };

export function ReleaseRecovery({
  target,
  onFindReplacement,
  onRecovered,
}: {
  target: RecoveryTarget;
  onFindReplacement?: () => void;
  onRecovered?: () => void;
}) {
  const [panel, setPanel] = React.useState<Panel>({ kind: "closed" });
  const [pending, setPending] = React.useState(false);
  const request = React.useRef<AbortController | null>(null);
  React.useEffect(
    () => () => {
      request.current?.abort();
    },
    [],
  );

  function close() {
    if (pending) return;
    request.current?.abort();
    request.current = null;
    setPanel({ kind: "closed" });
  }

  async function run(current?: Extract<Panel, { kind: "preview" }>) {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    const { signal } = controller;
    if (current) setPending(true);
    else setPanel({ kind: "loading" });
    try {
      if (!current) {
        const preview = await previewRecovery(target, { signal });
        if (!signal.aborted) setPanel({ kind: "preview", preview });
      } else if (current.approval) {
        const { message } = await executeRecovery({
          target,
          review_id: current.approval.review_id,
        });
        if (!signal.aborted) {
          setPanel({ kind: "done", message });
          onRecovered?.();
        }
      } else if (current.preview.revision) {
        const approval = await reviewRecovery(
          { target, revision: current.preview.revision },
          { signal },
        );
        if (!signal.aborted) setPanel({ ...current, approval });
      }
    } catch (error) {
      if (signal.aborted) return;
      const message =
        error instanceof ApiError && error.status === 409
          ? "The action changed or expired. Preview recovery again."
          : "Could not verify this action. Check the current status before you try again.";
      setPanel({ kind: "error", message });
    } finally {
      if (request.current === controller) {
        request.current = null;
        setPending(false);
      }
    }
  }

  return (
    <>
      <Button
        type="button"
        variant="link"
        size="sm"
        className="self-start px-0 text-xs text-muted-foreground"
        onClick={() => void run()}
      >
        Preview recovery
      </Button>
      <ResponsiveDialog
        open={panel.kind !== "closed"}
        onOpenChange={(open) => {
          if (!open) close();
        }}
      >
        <ResponsiveDialogContent className="max-w-[95vw] sm:max-w-md" showCloseButton={!pending}>
          <ResponsiveDialogHeader>
            <ResponsiveDialogTitle>
              {panel.kind === "preview" ? choices[panel.preview.action] : "Release recovery"}
            </ResponsiveDialogTitle>
            <ResponsiveDialogDescription>
              {panel.kind === "preview"
                ? panel.preview.reason
                : panel.kind === "done" || panel.kind === "error"
                  ? panel.message
                  : "Checking the current release and library…"}
            </ResponsiveDialogDescription>
          </ResponsiveDialogHeader>
          {panel.kind === "preview" && panel.approval ? (
            <p role="status" className="text-sm">
              Confirm this action before {new Date(panel.approval.expires_at).toLocaleTimeString()}.
              A change to the selection requires a new review.
            </p>
          ) : null}
          <ResponsiveDialogFooter>
            <Button type="button" variant="outline" disabled={pending} onClick={close}>
              {panel.kind === "done" || panel.kind === "error" ? "Close" : "Cancel"}
            </Button>
            {panel.kind === "preview" && panel.preview.revision ? (
              <Button type="button" disabled={pending} onClick={() => void run(panel)}>
                {pending ? "Checking…" : panel.approval ? "Confirm" : "Review"}
              </Button>
            ) : null}
            {panel.kind === "preview" &&
            panel.preview.action === "find_another_release" &&
            onFindReplacement ? (
              <Button
                type="button"
                onClick={() => {
                  close();
                  onFindReplacement();
                }}
              >
                Search
              </Button>
            ) : null}
          </ResponsiveDialogFooter>
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </>
  );
}
