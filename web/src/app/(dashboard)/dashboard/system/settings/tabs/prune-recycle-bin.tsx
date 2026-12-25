"use client";
import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  deleteRecycledTitle,
  listRecycledTitles,
  restoreRecycledTitle,
} from "@/lib/api/gen/endpoints/prune/prune";
import { apiErrorDetail } from "@/lib/api/error-detail";
import type { RecycledTitle } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { formatBytes } from "@/lib/status";
import { PolicySection } from "./policy-fields";

/** Titles that prune moved away. Hidden while the bin is off and empty. */
export function PruneRecycleBin({ active, enabled }: { active: boolean; enabled: boolean }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = React.useState<RecycledTitle | null>(null);
  const bin = useQuery({
    queryKey: qk.prune.recycleBin(),
    enabled: active,
    queryFn: ({ signal }) => listRecycledTitles({ signal }),
  });
  const change = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "restore" | "delete" }) =>
      action === "restore" ? restoreRecycledTitle(id) : deleteRecycledTitle(id),
    onSuccess: (_data, { action }) =>
      toast.success(action === "restore" ? "Title restored" : "Files deleted"),
    onError: (error) => toast.error(apiErrorDetail(error, "The change failed. Try again.")),
    onSettled: () => qc.invalidateQueries({ queryKey: qk.prune.all }),
  });
  const titles = bin.data ?? [];
  if (!enabled && titles.length === 0) return null;
  return (
    <PolicySection
      title="Recycle Bin"
      description="A restored title gets its files back and is not skipped any more. Its waiting time starts again."
    >
      {bin.isError ? (
        <p role="alert" className="text-sm">
          Failed to load the recycle bin.{" "}
          <Button variant="outline" size="sm" onClick={() => bin.refetch()}>
            Retry
          </Button>
        </p>
      ) : titles.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {bin.isPending ? "Loading…" : "The recycle bin is empty."}
        </p>
      ) : (
        <ul className="divide-y text-sm">
          {titles.map((title) => (
            <li key={title.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="min-w-0">
                <p className="font-medium break-words">{title.title}</p>
                <p className="text-xs text-muted-foreground">
                  {formatBytes(title.size_bytes)} · deleted on{" "}
                  {new Date(title.expires_at).toLocaleDateString()}
                </p>
              </div>
              <div className="flex gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={change.isPending}
                  onClick={() => change.mutate({ id: title.id, action: "restore" })}
                >
                  Restore
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={change.isPending}
                  onClick={() => setConfirm(title)}
                >
                  Delete now
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <AlertDialog open={confirm !== null} onOpenChange={(open) => !open && setConfirm(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete the files of {confirm?.title}?</AlertDialogTitle>
            <AlertDialogDescription>
              The files are deleted from the disk now. You cannot undo this action.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (confirm) change.mutate({ id: confirm.id, action: "delete" });
                setConfirm(null);
              }}
            >
              Delete files
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </PolicySection>
  );
}
