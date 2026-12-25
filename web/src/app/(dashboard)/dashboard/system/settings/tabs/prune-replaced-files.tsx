"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { deleteReplacedFiles, listReplacedFiles } from "@/lib/api/gen/endpoints/prune/prune";
import { apiErrorDetail } from "@/lib/api/error-detail";
import type { ReplacedFileRead } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { formatBytes } from "@/lib/status";
import { PolicySection } from "./policy-fields";

const SHOWN = 50;
// The server accepts this number of files in one request.
const MAX_DELETE = 500;

/** The old copies that quality upgrades left on the disk. */
export function PruneReplacedFiles({ active, recycles }: { active: boolean; recycles: boolean }) {
  const qc = useQueryClient();
  const replaced = useQuery({
    queryKey: qk.prune.replaced(),
    enabled: active,
    queryFn: ({ signal }) => listReplacedFiles({ signal }),
  });
  const remove = useMutation({
    mutationFn: (files: ReplacedFileRead[]) =>
      deleteReplacedFiles({ file_ids: files.map((file) => file.file_id) }),
    onSuccess: (result) => {
      const failed = Object.values(result.failed);
      if (failed.length > 0) toast.error(`${failed.length} not deleted: ${failed[0]}`);
      if (result.deleted_count > 0)
        toast.success(
          `Deleted ${result.deleted_count} replaced file(s), ${formatBytes(result.freed_bytes)}`,
        );
    },
    onError: (error) => toast.error(apiErrorDetail(error, "The change failed. Try again.")),
    onSettled: () => qc.invalidateQueries({ queryKey: qk.prune.all }),
  });
  const files = replaced.data ?? [];
  const ask = async (selected: ReplacedFileRead[]) => {
    const confirmed = await confirmAction({
      title:
        selected.length === 1
          ? `Delete the old file of ${selected[0].title}?`
          : `Delete ${selected.length} replaced files?`,
      description: recycles
        ? "The files go to the recycle bin. The better files stay."
        : "The files are deleted from the disk now. The better files stay. You cannot undo this action.",
      confirmLabel: "Delete files",
    });
    if (confirmed) remove.mutate(selected);
  };
  const all = files.slice(0, MAX_DELETE);
  return (
    <PolicySection
      title="Replaced Files"
      description="A quality upgrade keeps the old file. This list shows each file that has a better copy. Files of titles set to Keep forever, files with a download, and files that somebody did not finish are not in the list."
      action={
        files.length > 1 ? (
          <Button variant="outline" disabled={remove.isPending} onClick={() => void ask(all)}>
            Delete {all.length} files (
            {formatBytes(all.reduce((sum, file) => sum + file.size_bytes, 0))})
          </Button>
        ) : undefined
      }
    >
      {replaced.isError ? (
        <p role="alert" className="text-sm">
          Failed to load the replaced files.{" "}
          <Button variant="outline" size="sm" onClick={() => replaced.refetch()}>
            Retry
          </Button>
        </p>
      ) : files.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {replaced.isPending ? "Loading…" : "No file has a better copy."}
        </p>
      ) : (
        <ul className="divide-y text-sm">
          {files.slice(0, SHOWN).map((file) => (
            <li
              key={file.file_id}
              className="flex flex-wrap items-center justify-between gap-2 py-2"
            >
              <div className="min-w-0">
                <p className="font-medium break-words">{file.title}</p>
                <p className="text-xs text-muted-foreground">
                  {file.file}, replaced by {file.kept} on{" "}
                  {new Date(file.replaced_at).toLocaleDateString()} · {formatBytes(file.size_bytes)}
                </p>
              </div>
              <Button
                variant="outline"
                size="sm"
                aria-label={`Delete the old file of ${file.title}`}
                disabled={remove.isPending}
                onClick={() => void ask([file])}
              >
                Delete
              </Button>
            </li>
          ))}
          {files.length > SHOWN && (
            <li className="py-2 text-muted-foreground">{files.length - SHOWN} more files</li>
          )}
        </ul>
      )}
    </PolicySection>
  );
}
