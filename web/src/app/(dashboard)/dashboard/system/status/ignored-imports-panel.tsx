"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderCheck, FolderMinus, LoaderCircle } from "lucide-react";
import { toast } from "sonner";

import { DataList, type ColumnDef } from "@/components/data-list";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
} from "@/components/ui/responsive-dialog";
import { listIgnoredPaths, unignorePath } from "@/lib/api/gen/endpoints/imports/imports";
import type { IgnoredImportPathRead } from "@/lib/api/gen/models";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { STATUS_ERROR_MESSAGE } from "@/lib/status";
import { qk } from "@/lib/query-keys";

export function StatusIgnoredImportsPanel({ enabled }: { enabled: boolean }) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<IgnoredImportPathRead | null>(null);
  const query = useQuery({
    queryKey: qk.diagnostics.ignoredImports(),
    enabled,
    queryFn: ({ signal }) => listIgnoredPaths({ signal }),
  });
  const mutation = useMutation({
    mutationFn: async (ignored_id: string) => {
      await unignorePath(ignored_id);
    },
    onSuccess: async () => {
      toast.success("Path is no longer ignored");
      setSelected(null);
      await queryClient.invalidateQueries({ queryKey: qk.diagnostics.ignoredImports() });
    },
    onError: (error) => toast.error(apiErrorDetail(error, "Failed to update ignored paths")),
  });

  const columns: ColumnDef<IgnoredImportPathRead>[] = [
    {
      id: "path",
      header: "Path",
      width: "minmax(0,2fr)",
      mono: true,
      mobile: { role: "title" },
      render: (row) => <span className="font-mono text-xs break-all">{row.path}</span>,
    },
    {
      id: "ignored",
      header: "Ignored",
      width: "minmax(0,1fr)",
      mobile: { role: "subtitle" },
      render: (row) => new Date(row.created_at).toLocaleString(),
    },
  ];

  if (query.isError) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Failed to load ignored imports</AlertTitle>
        <AlertDescription className="flex items-center gap-2">
          {STATUS_ERROR_MESSAGE}
          <Button variant="outline" size="sm" onClick={() => query.refetch()}>
            Retry
          </Button>
        </AlertDescription>
      </Alert>
    );
  }
  if (query.isPending) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <LoaderCircle className="h-4 w-4 animate-spin" />
        Loading ignored imports…
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        Folders on this list are skipped by every library scan. After you stop ignoring a folder, it
        appears on the Imports page again after the next library scan. This action does not start a
        scan or import.
      </p>
      <DataList<IgnoredImportPathRead>
        data={query.data ?? []}
        getId={(row) => row.id}
        columns={columns}
        disableSelection
        urlSync={false}
        pageSize={0}
        searchPlaceholder="Search ignored imports…"
        searchMatch={(row, q) => row.path.toLowerCase().includes(q.toLowerCase())}
        emptyIcon={<FolderMinus />}
        emptyTitle="No ignored imports"
        rowActionsWidth="130px"
        rowActions={(row) => (
          <Button
            variant="outline"
            size="sm"
            disabled={mutation.isPending}
            onClick={() => setSelected(row)}
          >
            Stop ignoring
          </Button>
        )}
        mobileActions={(row) => [
          {
            id: "stop-ignoring",
            label: "Stop ignoring",
            icon: <FolderCheck />,
            primary: true,
            disabled: mutation.isPending,
            onSelect: () => setSelected(row),
          },
        ]}
      />
      <ResponsiveDialog
        open={selected !== null}
        onOpenChange={(open) => {
          if (!open && !mutation.isPending) setSelected(null);
        }}
      >
        <ResponsiveDialogContent showCloseButton={!mutation.isPending}>
          <ResponsiveDialogHeader>
            <ResponsiveDialogTitle>Stop ignoring folder?</ResponsiveDialogTitle>
            <ResponsiveDialogDescription>
              This folder can appear on the Imports page after the next library scan. This action
              does not start a scan, import, or download.
            </ResponsiveDialogDescription>
          </ResponsiveDialogHeader>
          <p className="text-sm break-all">{selected?.path}</p>
          <ResponsiveDialogFooter>
            <Button
              variant="outline"
              disabled={mutation.isPending}
              onClick={() => setSelected(null)}
            >
              Cancel
            </Button>
            <Button
              disabled={mutation.isPending || !selected}
              onClick={() => {
                if (selected && !mutation.isPending) mutation.mutate(selected.id);
              }}
            >
              Confirm stop ignoring
            </Button>
          </ResponsiveDialogFooter>
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </div>
  );
}
