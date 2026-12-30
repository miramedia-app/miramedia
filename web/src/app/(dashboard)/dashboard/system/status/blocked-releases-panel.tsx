"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, LoaderCircle, UnlockKeyhole } from "lucide-react";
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
import {
  listBlockSources,
  listTorrentBlocks,
  unblockTorrentHash,
} from "@/lib/api/gen/endpoints/torrents/torrents";
import type { TorrentBlockRead } from "@/lib/api/gen/models";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { STATUS_ERROR_MESSAGE } from "@/lib/status";
import { qk } from "@/lib/query-keys";

const REASON_LABELS: Record<string, string> = {
  user_blocked: "Blocked by user",
  no_meaningful_video: "No real video in payload",
  no_video_files: "No video files",
  import_failed: "No file matched the title",
};

export function StatusBlockedReleasesPanel({ enabled }: { enabled: boolean }) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<TorrentBlockRead | null>(null);
  const query = useQuery({
    queryKey: qk.diagnostics.blockedReleases(),
    enabled,
    queryFn: ({ signal }) => listTorrentBlocks({ signal }),
  });
  const sources = useQuery({
    queryKey: [...qk.diagnostics.blockedReleases(), "sources"],
    enabled,
    queryFn: ({ signal }) => listBlockSources({ signal }),
  });
  const byHash = new Map(sources.data?.blocks.map((item) => [item.info_hash, item]));
  const mutation = useMutation({
    mutationFn: async (info_hash: string) => {
      await unblockTorrentHash(info_hash);
    },
    onSuccess: async () => {
      toast.success("Release unblocked");
      setSelected(null);
      await queryClient.invalidateQueries({ queryKey: qk.diagnostics.blockedReleases() });
    },
    onError: (error) => toast.error(apiErrorDetail(error, "Failed to unblock release")),
  });

  const columns: ColumnDef<TorrentBlockRead>[] = [
    {
      id: "title",
      header: "Title",
      width: "minmax(0,1.4fr)",
      mobile: { role: "title" },
      render: (row) => {
        const source = byHash.get(row.info_hash.toLowerCase());
        return (
          <div className="break-words">
            {row.title ?? "Unknown release"}
            {source?.observed_on.length ? (
              <p className="text-xs text-muted-foreground">
                Observed on {source.observed_on.join(", ")}
              </p>
            ) : null}
            {source?.selected_from.length ? (
              <p className="text-xs text-muted-foreground">
                Selected from {source.selected_from.join(", ")}
              </p>
            ) : null}
          </div>
        );
      },
    },
    {
      id: "reason",
      header: "Reason",
      width: "minmax(0,1fr)",
      mobile: { role: "subtitle" },
      render: (row) => REASON_LABELS[row.reason] ?? row.reason,
    },
    {
      id: "blocked",
      header: "Blocked",
      width: "minmax(0,1fr)",
      mobile: { role: "meta" },
      render: (row) => new Date(row.blocked_at).toLocaleString(),
    },
    {
      id: "hash",
      header: "Hash",
      width: "minmax(0,1fr)",
      hideBelow: "lg",
      mono: true,
      mobile: { role: "hidden" },
      render: (row) => <span className="font-mono text-xs break-all">{row.info_hash}</span>,
    },
  ];

  if (query.isError) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Failed to load blocked releases</AlertTitle>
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
        Loading blocked releases…
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        Releases on this list are refused when downloaded and skipped by automatic acquisition.
        Unblock a release to make it eligible again. This action does not start a search or
        download.
      </p>
      {sources.data?.sources.length ? (
        <div className="text-sm">
          <p>Confirmed screening failures in the last {sources.data.window_days} days</p>
          <ul className="flex flex-wrap gap-x-6 text-muted-foreground">
            {sources.data.sources.map(({ source, failures, selected }) => (
              <li key={source}>
                {source} · {failures} of {selected} unique selected releases
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <DataList<TorrentBlockRead>
        data={query.data ?? []}
        getId={(row) => row.info_hash}
        columns={columns}
        disableSelection
        urlSync={false}
        pageSize={0}
        searchPlaceholder="Search blocked releases…"
        searchMatch={(row, q) =>
          `${row.title ?? ""} ${row.reason} ${row.info_hash}`
            .toLowerCase()
            .includes(q.toLowerCase())
        }
        emptyIcon={<Ban />}
        emptyTitle="No blocked releases."
        rowActions={(row) => (
          <Button
            variant="outline"
            size="sm"
            disabled={mutation.isPending}
            onClick={() => setSelected(row)}
          >
            Unblock
          </Button>
        )}
        mobileActions={(row) => [
          {
            id: "unblock",
            label: "Unblock",
            icon: <UnlockKeyhole />,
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
            <ResponsiveDialogTitle>Unblock release?</ResponsiveDialogTitle>
            <ResponsiveDialogDescription>
              This makes the release eligible for future searches and automatic downloads. It does
              not start a search, download, or library scan.
            </ResponsiveDialogDescription>
          </ResponsiveDialogHeader>
          <p className="text-sm break-all">{selected?.title ?? selected?.info_hash}</p>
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
                if (selected && !mutation.isPending) mutation.mutate(selected.info_hash);
              }}
            >
              Confirm
            </Button>
          </ResponsiveDialogFooter>
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </div>
  );
}
