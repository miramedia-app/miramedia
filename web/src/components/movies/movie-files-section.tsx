"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import { Ban, Check, EllipsisVertical, Eye, EyeOff, Trash2 } from "lucide-react";

import {
  DataListBulkBar,
  DataListSection,
  DataListSectionSelectToggle,
  MobilePrimaryAction,
  useSectionSelectMode,
} from "@/components/data-list";
import type { BulkAction, ColumnDef } from "@/components/data-list/types";
import { DirectDownloadAction } from "@/components/direct-download-action";
import { useFeatures } from "@/components/providers/features-provider";
import { BulkActionButtons, SelectionBar } from "@/components/selection-bar";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { StatusPill } from "@/components/ui/status-pill";
import { MetaPill, TypePill } from "@/components/ui/type-pill";
import { WatchedMenuItems } from "@/components/watchlists/watched-button";
import type { MovieDetailState, MovieFileRow } from "@/hooks/use-movie-detail";
import { useSetWatched } from "@/hooks/use-watched-state";
import type { PublicMovie } from "@/lib/api/gen/models";
import { languageName } from "@/lib/languages";
import { importedFileRowActions } from "@/lib/media-download";
import { subtitleFileLabel } from "@/lib/show-detail";
import { formatFileSuffix, getFullyQualifiedMediaName, getTorrentQualityString } from "@/lib/utils";
import { watchlistOverflowActionsEnabled } from "@/lib/watchlists";

const VideoPlayerDialog = dynamic(
  () => import("@/components/video-player-dialog").then((m) => m.VideoPlayerDialog),
  { ssr: false },
);

function columns(originalLanguage: string | null | undefined): ColumnDef<MovieFileRow>[] {
  return [
    {
      id: "title",
      header: "Title",
      width: "minmax(0,1fr)",
      mobile: { role: "title" },
      render: (r) => (
        <span className="truncate text-sm text-muted-foreground">
          {r.data.file_name ?? (r.kind === "file" ? formatFileSuffix(r.data) : null)}
        </span>
      ),
    },
    {
      id: "type",
      header: "Type",
      width: "96px",
      mobile: { role: "meta", order: 1 },
      render: (r) => <TypePill>{r.kind === "file" ? "Video" : "Subtitle"}</TypePill>,
    },
    {
      id: "language",
      header: "Language",
      width: "120px",
      mobile: { role: "meta", order: 3 },
      render: (r) => {
        if (r.kind === "subtitle") return <MetaPill>{subtitleFileLabel(r.data)}</MetaPill>;
        return originalLanguage ? <MetaPill>{languageName(originalLanguage)}</MetaPill> : null;
      },
    },
    {
      id: "quality",
      header: "Quality",
      width: "84px",
      mobile: { role: "meta", order: 2 },
      render: (r) =>
        r.kind === "file" ? (
          <MetaPill className="font-mono">{getTorrentQualityString(r.data.quality)}</MetaPill>
        ) : null,
    },
    {
      id: "status",
      header: "Status",
      width: "112px",
      mobile: { role: "meta", order: 0 },
      render: (r) => (
        <StatusPill
          status={r.kind === "file" ? (r.data.file_status ?? "queued") : "imported"}
          className="capitalize"
        />
      ),
    },
  ];
}

/** The videos and subtitles of a movie, with their actions. */
export function MovieFilesSection({
  movie,
  detail,
  isSuperuser,
}: {
  movie: PublicMovie;
  detail: MovieDetailState;
  isSuperuser: boolean;
}) {
  const { fileRows, selectedFiles, clearFiles, toggleAllFiles, bulkWorking, setSkipped } = detail;
  const { open: openDelete } = detail.deleteDialog;
  const { watchlists, custom_lists, streaming, downloads } = useFeatures();
  const { markWatched } = watchlistOverflowActionsEnabled({ watchlists, custom_lists });
  const setWatched = useSetWatched();
  const mode = useSectionSelectMode(clearFiles);
  const movieId = movie.id!;
  const count = selectedFiles.size;
  const canSelect = isSuperuser && fileRows.length > 0;

  const markMovie = (watched: boolean) =>
    setWatched.mutate({ media_kind: "movie", media_id: movieId, watched });
  const bulkActions: BulkAction<string>[] = [
    {
      id: "watched",
      label: "Watched",
      icon: <Eye className="h-4 w-4" />,
      onRun: () => markMovie(true),
      disabled: bulkWorking || setWatched.isPending,
    },
    {
      id: "unwatched",
      label: "Unwatched",
      icon: <EyeOff className="h-4 w-4" />,
      onRun: () => markMovie(false),
      disabled: bulkWorking || setWatched.isPending,
    },
    {
      id: "wanted",
      label: "Wanted",
      icon: <Check className="h-4 w-4" />,
      onRun: () => void setSkipped(false),
      disabled: bulkWorking,
    },
    {
      id: "skipped",
      label: "Skipped",
      icon: <Ban className="h-4 w-4" />,
      onRun: () => void setSkipped(true),
      disabled: bulkWorking,
    },
    {
      id: "delete",
      label: "Delete",
      icon: <Trash2 className="h-4 w-4" />,
      variant: "destructive",
      onRun: () => openDelete({ type: "bulk-files" }),
      disabled: bulkWorking || count === 0,
    },
  ];

  const fileColumns = React.useMemo(
    () => columns(movie.original_language),
    [movie.original_language],
  );
  const title = getFullyQualifiedMediaName(movie);
  const rowActions = React.useCallback(
    (row: MovieFileRow) => {
      const { showPlayer, showDownload } = importedFileRowActions({
        streaming,
        downloads,
        imported: row.kind === "file" && row.data.file_status === "imported",
      });
      const showWatched = row.kind === "file" && markWatched;
      return (
        <>
          {row.kind === "file" && showPlayer && (
            <MobilePrimaryAction>
              <VideoPlayerDialog
                mediaType="movie"
                mediaId={movieId}
                fileId={row.data.id!}
                title={title}
                buttonVariant="ghost"
                buttonSize="icon"
              />
            </MobilePrimaryAction>
          )}
          {row.kind === "file" && showDownload && (
            <DirectDownloadAction
              mediaType="movie"
              mediaId={movieId}
              fileId={row.data.id!}
              buttonVariant="ghost"
              buttonSize="icon"
            />
          )}
          {(showWatched || isSuperuser) && (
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
                {row.kind === "file" && <WatchedMenuItems mediaKind="movie" mediaId={movieId} />}
                {isSuperuser && (
                  <DropdownMenuItem
                    className="text-destructive"
                    onClick={() =>
                      openDelete(
                        row.kind === "file"
                          ? {
                              type: "file",
                              fileId: row.data.id!,
                              sourceInfoHash: row.data.source_info_hash,
                            }
                          : { type: "movie-subtitle", fileName: row.data.file_name },
                      )
                    }
                  >
                    <Trash2 className="mr-2 h-4 w-4" />
                    Delete
                  </DropdownMenuItem>
                )}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </>
      );
    },
    [movieId, title, isSuperuser, markWatched, streaming, downloads, openDelete],
  );

  return (
    <>
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">Downloads</h2>
        {mode.isMobile && canSelect && (
          <DataListSectionSelectToggle selectMode={mode.mobileSelectMode} onToggle={mode.toggle} />
        )}
      </div>
      {!mode.isMobile && canSelect && (
        <SelectionBar
          allChecked={count === fileRows.length}
          indeterminate={count > 0 && count < fileRows.length}
          onAllCheckedChange={toggleAllFiles}
          onDeselectAll={clearFiles}
          summary={
            count > 0 ? `${count} file${count !== 1 ? "s" : ""} selected` : "Select all files"
          }
          actions={<BulkActionButtons actions={bulkActions} />}
        />
      )}
      <DataListSection<MovieFileRow>
        data={fileRows}
        getId={(r) => r.id}
        selectable={isSuperuser}
        selectedIds={selectedFiles}
        onToggleSelected={detail.toggleFile}
        onToggleAllSelected={toggleAllFiles}
        mobileShowSelect={mode.selectMode}
        emptyTitle="No files downloaded yet."
        columns={fileColumns}
        rowActions={rowActions}
      />
      {mode.isMobile && isSuperuser && (
        <DataListBulkBar<string>
          count={count}
          selectedItems={[...selectedFiles]}
          actions={bulkActions}
          onClear={clearFiles}
        />
      )}
    </>
  );
}
