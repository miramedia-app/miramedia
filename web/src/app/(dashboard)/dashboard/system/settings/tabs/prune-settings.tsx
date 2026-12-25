"use client";
import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { DataList, type ColumnDef } from "@/components/data-list";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
} from "@/components/ui/responsive-dialog";
import { enqueuePrune, listPruneRuns, previewPrune } from "@/lib/api/gen/endpoints/prune/prune";
import type { PruneRunItem, PrunePreviewItem, PruneSettingsSchema } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { formatBytes } from "@/lib/status";
import { Switch } from "@/components/ui/switch";
import type { AnyObj, SetPath } from "../_shared";
import { PolicyField, PolicySwitchRow } from "./policy-fields";
import { PruneRecycleBin } from "./prune-recycle-bin";
function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}
type Prune = PruneSettingsSchema;
type Item = PrunePreviewItem;
/** A title of the last run that did not end as planned, with the cause. */
function runProblem(item: PruneRunItem): string | null {
  if (item.result === "failed") return `Failed: ${item.message ?? "no reason recorded"}`;
  if (item.result === "skipped") return `Skipped: ${item.message ?? "no reason recorded"}`;
  if (item.result === "not_started") return "Not started: the run stopped first";
  return null;
}
export function PruneSettings({
  prune,
  setPrunePath,
  active,
  dirty,
}: {
  prune: AnyObj;
  setPrunePath: SetPath;
  active: boolean;
  dirty: boolean;
}) {
  const p = prune as Prune;
  const qc = useQueryClient();
  const [confirm, setConfirm] = React.useState<"apply" | "run" | null>(null);
  const preview = useQuery({
    queryKey: qk.prune.preview(),
    enabled: active,
    queryFn: async ({ signal }) => {
      try {
        return await previewPrune(undefined, { signal });
      } catch (err) {
        if (isAbortError(err)) throw err;
        throw new Error("Failed to load prune preview");
      }
    },
  });
  const runs = useQuery({
    queryKey: qk.prune.runs(),
    enabled: active,
    refetchInterval: active ? 10000 : false,
    queryFn: async ({ signal }) => {
      try {
        return await listPruneRuns(undefined, { signal });
      } catch (err) {
        if (isAbortError(err)) throw err;
        throw new Error("Failed to load prune runs");
      }
    },
  });
  const run = useMutation({
    mutationFn: async () => {
      try {
        await enqueuePrune();
      } catch {
        throw new Error("Failed to queue prune run. Try again.");
      }
    },
    onSuccess: async () => {
      setConfirm(null);
      toast.success("Prune run queued");
      await qc.invalidateQueries({ queryKey: qk.prune.all });
    },
  });
  const setPath: SetPath = (path, value) => {
    setPrunePath(path, value);
    if (path[0] === "enabled" && value === false) setPrunePath(["apply"], false);
  };
  const field = (
    key: keyof Prune,
    label: string,
    fallback: string | number,
    extra?: Pick<
      React.ComponentProps<typeof PolicyField>,
      "options" | "optionLabels" | "description"
    >,
  ) => (
    <PolicyField
      key={key}
      path={["prune", key]}
      label={label}
      value={(p[key] ?? fallback) as string | number}
      setPath={setPath}
      min={key === "max_deletes_per_run" ? 1 : 0}
      {...extra}
    />
  );
  const toggle = (key: keyof Prune, label: string, fallback: boolean, description?: string) => (
    <PolicySwitchRow
      key={key}
      path={["prune", key]}
      label={label}
      description={description}
      checked={Boolean(p[key] ?? fallback)}
      setPath={setPath}
      framed={false}
    />
  );
  const columns: ColumnDef<Item>[] = [
    {
      id: "title",
      header: "Title",
      width: "minmax(0,1fr)",
      mobile: { role: "title" },
      render: (i) => i.title,
    },
    { id: "kind", header: "Kind", width: "100px", mobile: { role: "meta" }, render: (i) => i.kind },
    {
      id: "size",
      header: "Size",
      width: "110px",
      mobile: { role: "meta" },
      render: (i) => formatBytes(i.size_bytes),
    },
    {
      id: "reason",
      header: "Reason",
      width: "minmax(0,1fr)",
      mobile: { role: "subtitle" },
      render: (i) => <span className="break-words">{i.reason}</span>,
    },
  ];
  const last = runs.data?.[0];
  const recycles = (p.recycle_days ?? 0) > 0;
  const problems = (last?.items ?? []).flatMap((item) => {
    const problem = runProblem(item);
    return problem ? [{ item, problem }] : [];
  });
  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle>Prune Settings</CardTitle>
          <CardDescription>
            Free disk space by deleting titles that match your rules. All files of a deleted title
            are deleted, including quality-upgrade extras. Deleted titles are marked skipped, so
            automatic downloads do not get them again.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <PruneSection
            title="Automatic Prune"
            description="Every night, check the library against the saved Rules and Deletion Triggers. Until Delete files is on, each run is only a preview and deletes nothing."
            action={
              <Switch
                aria-label="Automatic Prune"
                className="coarse:after:-inset-y-3.5"
                checked={p.enabled ?? false}
                onCheckedChange={(v) => setPath(["enabled"], v)}
              />
            }
          >
            <PolicySwitchRow
              path={["prune", "apply"]}
              label="Delete files"
              description={
                recycles
                  ? "Move the files of selected titles to the recycle bin."
                  : "Permanently delete the files of selected titles. The recycle bin is off."
              }
              checked={p.apply ?? false}
              setPath={setPath}
              framed={false}
              disabled={!p.enabled}
              onEnable={() => setConfirm("apply")}
            />
            {toggle("notify", "Notify after each run", true)}
          </PruneSection>

          <PruneSection
            title="Rules"
            description="A title can be deleted only when it matches every rule that is set. A rule set to 0 is off. With no rules set, nothing is deleted."
          >
            <div className="grid gap-4 md:grid-cols-2">
              {toggle("include_movies", "Movies", true, "Apply the rules to movies.")}
              {toggle("include_episodes", "Episodes", true, "Apply the rules to episodes.")}
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              {field("watched_days", "Days since last watched", 0)}
              {field("play_count", "Minimum play count", 0)}
              {field("added_days", "Days since imported", 0)}
              {field("released_days", "Days since release", 0)}
              {field("watched_by", "Watch rules must match for", "all", {
                options: ["all", "any"],
                optionLabels: { all: "All users", any: "Any user" },
                description: "Uses MiraMedia watch history only.",
              })}
              {field("grace_days", "Wait before deleting (days)", 7, {
                description: "Extra days after a title first matches the rules.",
              })}
            </div>
          </PruneSection>

          <PruneSection
            title="Deletion Triggers"
            description="Choose what makes a run delete matching titles. Turn on at least one trigger. With both off, runs select nothing."
          >
            {toggle(
              "expiry_enabled",
              "Delete all matching titles",
              false,
              "Each run deletes every title that matches the rules, up to the run limit.",
            )}
            {toggle(
              "space_enabled",
              "Delete only when disk space is low",
              false,
              "Delete matching titles from a disk only when its free space is below the minimum, until it reaches the target.",
            )}
            {p.space_enabled && (
              <div className="grid gap-4 md:grid-cols-2">
                {field("min_free_gb", "Minimum free space (GiB)", 0)}
                {field("target_free_gb", "Target free space (GiB)", 0, {
                  description: "Must be equal to or more than the minimum.",
                })}
              </div>
            )}
          </PruneSection>

          <PruneSection
            title="Protections"
            description="Titles set to Keep forever, titles that still have a download, and titles that are playing are never deleted."
          >
            {toggle(
              "keep_latest_episode",
              "Keep the newest episode",
              true,
              "Never delete the last episode of a show that is in the library.",
            )}
            {toggle(
              "protect_watchlisted",
              "Keep titles on custom lists",
              true,
              "Never delete a title that is on a custom watchlist.",
            )}
            <div className="grid gap-4 md:grid-cols-2">
              {field("max_deletes_per_run", "Maximum titles per run", 50)}
              {field("recycle_days", "Days in the recycle bin", 0, {
                description:
                  "0 deletes files at once. Recycled files use disk space until the time ends or a disk is below the minimum free space.",
              })}
            </div>
          </PruneSection>

          <PruneSection
            title="Preview"
            description={
              dirty
                ? "Save your changes first. The preview and Run now use the saved settings."
                : `${preview.data?.eligible_count ?? "—"} titles match the rules. The list shows up to 50 titles that the next run selects.`
            }
            action={
              <Button
                disabled={
                  !p.enabled ||
                  dirty ||
                  preview.isError ||
                  runs.isError ||
                  preview.isPending ||
                  runs.isPending ||
                  run.isPending
                }
                onClick={() => {
                  run.reset();
                  setConfirm("run");
                }}
              >
                Run now
              </Button>
            }
          >
            {preview.isError ? (
              <p role="alert" className="text-sm">
                Failed to load prune preview.{" "}
                <Button variant="outline" size="sm" onClick={() => preview.refetch()}>
                  Retry preview
                </Button>
              </p>
            ) : (
              <DataList
                data={preview.data?.selected ?? []}
                getId={(i) => `${i.kind}:${i.media_id}`}
                columns={columns}
                loading={preview.isPending}
                disableSelection
                pageSize={0}
                urlSync={false}
                mobile={{ mode: "cards" }}
                emptyTitle="No titles selected"
                emptyDescription="Set at least one rule and turn on a deletion trigger."
              />
            )}
            {runs.isError ? (
              <p role="alert" className="text-sm">
                Failed to load prune runs.{" "}
                <Button variant="outline" size="sm" onClick={() => runs.refetch()}>
                  Retry runs
                </Button>
              </p>
            ) : last ? (
              <div className="space-y-1 text-sm">
                <p>
                  Last run: {new Date(last.started_at).toLocaleString()} ·{" "}
                  {last.dry_run ? "Preview only" : "Files deleted"} · {last.selected_count} selected
                  · {last.deleted_count} deleted · {formatBytes(last.freed_bytes)} freed
                </p>
                {last.error && (
                  <p role="alert" className="break-words text-destructive">
                    {last.error}
                  </p>
                )}
                {problems.length > 0 && (
                  <ul className="list-disc space-y-1 ps-5">
                    {problems.map(({ item, problem }) => (
                      <li key={`${item.kind}:${item.media_id}`} className="break-words">
                        {item.title} · {problem}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">No prune runs yet.</p>
            )}
            {run.isError && (
              <p role="alert" className="text-sm text-destructive">
                {run.error.message}
              </p>
            )}
          </PruneSection>
          <PruneRecycleBin active={active} enabled={recycles} />
        </CardContent>
      </Card>
      <ResponsiveDialog
        open={confirm !== null}
        onOpenChange={(open) => {
          if (!open && !run.isPending) setConfirm(null);
        }}
      >
        <ResponsiveDialogContent>
          <ResponsiveDialogHeader>
            <ResponsiveDialogTitle>
              {confirm === "apply"
                ? "Turn on deletions?"
                : p.apply
                  ? "Run library deletions?"
                  : "Run prune preview?"}
            </ResponsiveDialogTitle>
            <ResponsiveDialogDescription>
              {confirm === "apply"
                ? recycles
                  ? "After you save, scheduled and manual prune runs move all files of matching titles to the recycle bin."
                  : "After you save, scheduled and manual prune runs can permanently delete all files of matching titles. The recycle bin is off."
                : p.apply
                  ? recycles
                    ? "This run uses saved settings and moves the files of selected titles to the recycle bin. These titles are marked skipped."
                    : "This run uses saved settings and permanently deletes selected titles’ files. Deleted titles are marked skipped. This cannot be undone."
                  : "This run records selected titles only. No files are deleted."}
            </ResponsiveDialogDescription>
          </ResponsiveDialogHeader>
          {run.isError && (
            <p role="alert" className="text-destructive">
              {run.error.message}
            </p>
          )}
          <ResponsiveDialogFooter>
            <Button variant="outline" disabled={run.isPending} onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            <Button
              variant={confirm === "apply" || p.apply ? "destructive" : "default"}
              disabled={run.isPending}
              onClick={() => {
                if (confirm === "apply") {
                  setPrunePath(["apply"], true);
                  setConfirm(null);
                } else run.mutate();
              }}
            >
              {confirm === "apply"
                ? "Turn on Delete files"
                : run.isPending
                  ? "Queuing…"
                  : p.apply
                    ? "Delete files"
                    : "Run preview"}
            </Button>
          </ResponsiveDialogFooter>
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </>
  );
}
/** Bordered sub-section inside the Prune Settings card, in the Imports tab style. */
export function PruneSection({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="min-w-0 space-y-3 rounded-md border px-4 py-3">
      <div className="flex items-center justify-between gap-4">
        <div className="space-y-0.5">
          <h3 className="text-sm font-medium">{title}</h3>
          <p className="text-xs text-muted-foreground">{description}</p>
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
