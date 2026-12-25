"use client";

import * as React from "react";
import { EllipsisVertical, Pause, Play, RotateCcw, Trash2 } from "lucide-react";

import {
  DataListBulkBar,
  DataListSection,
  DataListSectionSelectToggle,
  useSectionSelectMode,
} from "@/components/data-list";
import type { BulkAction, ColumnDef } from "@/components/data-list/types";
import { BulkActionButtons, SelectionBar } from "@/components/selection-bar";
import { torrentProgressColumn, torrentStatusColumn } from "@/components/torrents/torrent-columns";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MetaPill } from "@/components/ui/type-pill";
import type { useBulkTorrentActions } from "@/hooks/use-bulk-torrent-actions";
import type { TorrentSelection } from "@/hooks/use-torrent-selection";
import type { RichTorrent } from "@/lib/api/gen/models";
import type { DeleteTarget } from "@/lib/show-detail";
import {
  cn,
  formatTorrentSeasonEpisodeLabel,
  getTorrentQualityString,
  getTorrentStatusString,
} from "@/lib/utils";

const TITLE_COLUMN: ColumnDef<RichTorrent> = {
  id: "title",
  header: "Torrent",
  width: "minmax(0,1fr)",
  mobile: { role: "title" },
  render: (t) => <span className="block truncate pr-4 text-sm font-medium">{t.title}</span>,
};
const EPISODES_COLUMN: ColumnDef<RichTorrent> = {
  id: "se",
  header: "S / E",
  width: "120px",
  hideBelow: "md",
  mobile: { role: "meta", order: 1 },
  render: (t) => {
    const label = formatTorrentSeasonEpisodeLabel(t.media?.seasons ?? [], t.media?.episodes ?? []);
    return label ? <MetaPill className="font-mono">{label}</MetaPill> : null;
  },
};
const OTHER_COLUMNS: ColumnDef<RichTorrent>[] = [
  {
    id: "quality",
    header: "Quality",
    width: "88px",
    mobile: { role: "meta", order: 2 },
    render: (t) => <MetaPill className="font-mono">{getTorrentQualityString(t.quality)}</MetaPill>,
  },
  { ...torrentProgressColumn(), mobile: { role: "subtitle" } },
  { ...torrentStatusColumn(), mobile: { role: "meta", order: 0 } },
];
const COLUMNS = {
  show: [TITLE_COLUMN, EPISODES_COLUMN, ...OTHER_COLUMNS],
  movie: [TITLE_COLUMN, ...OTHER_COLUMNS],
};

type MediaTorrentsSectionProps = {
  media: "show" | "movie";
  torrents: RichTorrent[];
  selection: TorrentSelection;
  actions: ReturnType<typeof useBulkTorrentActions>;
  bulkWorking: boolean;
  onDelete: (target: DeleteTarget) => void;
  headingClassName?: string;
};

/** The torrents of one show or movie, for an administrator. */
export function MediaTorrentsSection({
  media,
  torrents,
  selection,
  actions,
  bulkWorking,
  onDelete,
  headingClassName,
}: MediaTorrentsSectionProps) {
  const mode = useSectionSelectMode(selection.clear);
  const count = selection.selected.size;

  const bulkActions: BulkAction<string>[] = [
    {
      id: "pause",
      label: "Pause",
      icon: <Pause className="h-4 w-4" />,
      onRun: () => void actions.pause(selection.pausableIds),
      disabled: bulkWorking || selection.pausableIds.length === 0,
    },
    {
      id: "start",
      label: "Start",
      icon: <Play className="h-4 w-4" />,
      onRun: () => void actions.resume(selection.startableIds),
      disabled: bulkWorking || selection.startableIds.length === 0,
    },
    {
      id: "delete",
      label: "Delete",
      icon: <Trash2 className="h-4 w-4" />,
      variant: "destructive",
      onRun: () => onDelete({ type: "bulk-torrents" }),
      disabled: bulkWorking || count === 0,
    },
  ];

  const { pauseOne, resumeOne, retryOne } = actions;
  const rowActions = React.useCallback(
    (t: RichTorrent) => {
      const status = getTorrentStatusString(t.status);
      return (
        <>
          {status === "Downloading" && (
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground"
              onClick={() => pauseOne(t.id!)}
              title="Pause"
            >
              <Pause className="h-3.5 w-3.5" />
            </Button>
          )}
          {status === "Paused" && (
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground"
              onClick={() => resumeOne(t.id!)}
              title="Resume"
            >
              <Play className="h-3.5 w-3.5" />
            </Button>
          )}
          {status !== "Finished" && (
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground"
              onClick={() => retryOne(t.id!)}
              title="Retry"
            >
              <RotateCcw className="h-3.5 w-3.5" />
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger
              render={
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-7 w-7 text-muted-foreground"
                  aria-label="More actions"
                >
                  <EllipsisVertical className="h-4 w-4" />
                </Button>
              }
            />
            <DropdownMenuContent align="end">
              <DropdownMenuItem
                className="text-destructive"
                onClick={() =>
                  onDelete({ type: "torrent", torrentId: t.id!, torrentName: t.title })
                }
              >
                <Trash2 className="mr-2 h-4 w-4" />
                Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </>
      );
    },
    [onDelete, pauseOne, resumeOne, retryOne],
  );

  return (
    <>
      <div className={cn("mt-4 flex items-center justify-between", headingClassName)}>
        <h2 className="text-lg font-semibold">Torrents</h2>
        {mode.isMobile && torrents.length > 0 && (
          <DataListSectionSelectToggle selectMode={mode.mobileSelectMode} onToggle={mode.toggle} />
        )}
      </div>
      {torrents.length === 0 ? (
        <div className="rounded-lg border border-dashed px-5 py-8 text-center text-sm text-muted-foreground">
          No torrents for this {media}.
        </div>
      ) : (
        <>
          {!mode.isMobile && (
            <SelectionBar
              allChecked={selection.allSelected}
              indeterminate={selection.someSelected}
              onAllCheckedChange={selection.toggleAll}
              onDeselectAll={selection.clear}
              summary={
                count > 0
                  ? `${count} torrent${count !== 1 ? "s" : ""} selected`
                  : "Select all torrents"
              }
              actions={<BulkActionButtons actions={bulkActions} />}
            />
          )}
          <DataListSection<RichTorrent>
            data={torrents}
            getId={(t) => t.id!}
            selectable
            selectedIds={selection.selected}
            onToggleSelected={selection.toggleRow}
            mobileShowSelect={mode.selectMode}
            columns={COLUMNS[media]}
            rowActions={rowActions}
          />
        </>
      )}
      {mode.isMobile && (
        <DataListBulkBar<string>
          count={count}
          selectedItems={[...selection.selected]}
          actions={bulkActions}
          onClear={selection.clear}
        />
      )}
    </>
  );
}
