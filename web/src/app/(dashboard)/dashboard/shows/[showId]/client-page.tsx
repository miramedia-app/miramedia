"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import { Ban, Check, Eye, EyeOff, Trash2 } from "lucide-react";

import { useRouteUuid } from "@/lib/use-route-id";
import { Button } from "@/components/ui/button";
import { PageLoader } from "@/components/ui/page-loader";
import { DashboardHeader } from "@/components/dashboard-header";
import { BulkActionButtons, SelectionBar } from "@/components/selection-bar";
import {
  DataListBulkBar,
  DataListSectionSelectToggle,
  useSectionSelectMode,
} from "@/components/data-list";
import type { BulkAction } from "@/components/data-list/types";
import { ShowDetailHero } from "@/components/shows/show-detail-hero";
import { ShowTreeSection } from "@/components/shows/show-tree-section";
import { DeleteConfirmDialog } from "@/components/shows/delete-confirm-dialog";
import { useUser } from "@/components/providers/user-provider";
import { useShowDetail } from "@/hooks/use-show-detail";

// A user who is not an administrator does not load the torrent list.
const MediaTorrentsSection = dynamic(() =>
  import("@/components/torrents/media-torrents-section").then((m) => m.MediaTorrentsSection),
);

export default function ShowDetailClientPage() {
  const showId = useRouteUuid("showId");
  const { user } = useUser();
  const isSuperuser = !!user?.is_superuser;

  const detail = useShowDetail(showId);
  const {
    bundleQuery,
    show,
    torrents,
    subtitlesByEpisode,
    loadSubtitles,
    seasonHasAllSubtitles,
    treeRows,
    getEpisodeFiles,
    seasonFilesErrorIds,
    invalidateSeasonFiles,
    toggleSeason,
    toggleEpisode,
    allSelectedTreeIds,
    toggleTreeRowSelected,
    toggleSelectAllTreeRows,
    hasSelection,
    hasEpisodeOrSeasonSelection,
    selectedSeasons,
    selectedEpisodes,
    selectedFiles,
    allSeasonsSelected,
    someSeasonsSelected,
    toggleSelectAllSeasons,
    deselectAll,
    torrentSelection,
    torrentActions,
    bulkWorking,
    bulkSkip,
    bulkWatched,
    toggleEpisodeSkipped,
    toggleSeasonSkipped,
    deleteDialog,
    confirmDelete,
  } = detail;
  const { open: openDeleteModal } = deleteDialog;

  const treeSelect = useSectionSelectMode(deselectAll);
  const treeBulkActions = React.useMemo<BulkAction<string>[]>(
    () => [
      {
        id: "watched",
        label: "Watched",
        icon: <Eye className="h-4 w-4" />,
        onRun: () => void bulkWatched(true),
        disabled: bulkWorking || !hasEpisodeOrSeasonSelection,
      },
      {
        id: "unwatched",
        label: "Unwatched",
        icon: <EyeOff className="h-4 w-4" />,
        onRun: () => void bulkWatched(false),
        disabled: bulkWorking || !hasEpisodeOrSeasonSelection,
      },
      {
        id: "wanted",
        label: "Wanted",
        icon: <Check className="h-4 w-4" />,
        onRun: () => bulkSkip(false),
        disabled: bulkWorking || !hasEpisodeOrSeasonSelection,
      },
      {
        id: "skipped",
        label: "Skipped",
        icon: <Ban className="h-4 w-4" />,
        onRun: () => bulkSkip(true),
        disabled: bulkWorking || !hasEpisodeOrSeasonSelection,
      },
      {
        id: "delete",
        label: "Delete",
        icon: <Trash2 className="h-4 w-4" />,
        variant: "destructive",
        onRun: () => openDeleteModal({ type: "bulk-files" }),
        disabled: bulkWorking || selectedFiles.size === 0,
      },
    ],
    [
      bulkWatched,
      bulkSkip,
      bulkWorking,
      hasEpisodeOrSeasonSelection,
      selectedFiles.size,
      openDeleteModal,
    ],
  );

  // ── Render ──────────────────────────────────────────────────────────────
  if (!showId) {
    return (
      <>
        <DashboardHeader
          crumbs={[
            { label: "Dashboard", href: "/dashboard" },
            { label: "Shows", href: "/dashboard/shows" },
            { label: "Unknown" },
          ]}
        />
        <main className="p-4">
          <PageLoader />
        </main>
      </>
    );
  }

  if (bundleQuery.isError) {
    return (
      <>
        <DashboardHeader
          crumbs={[
            { label: "Dashboard", href: "/dashboard" },
            { label: "Shows", href: "/dashboard/shows" },
            { label: "Error" },
          ]}
        />
        <main className="p-4 text-destructive">Error loading show.</main>
      </>
    );
  }

  if (!show) {
    return (
      <>
        <DashboardHeader
          crumbs={[
            { label: "Dashboard", href: "/dashboard" },
            { label: "Shows", href: "/dashboard/shows" },
            { label: "Loading…" },
          ]}
        />
        <main className="p-4">
          <PageLoader label="Loading show data…" />
        </main>
      </>
    );
  }

  return (
    <>
      <DashboardHeader
        pageHasHeading
        crumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "Shows", href: "/dashboard/shows" },
          { label: show.name },
        ]}
      />
      <main className="flex w-full flex-col gap-4 p-4 sm:gap-6">
        <ShowDetailHero show={show} isSuperuser={isSuperuser} />

        {/* Downloads */}
        <div className="flex flex-col gap-3">
          <div className="sticky top-0 z-10 -mx-4 flex items-center justify-between bg-background/90 px-4 py-2 backdrop-blur lg:static lg:mx-0 lg:bg-transparent lg:p-0 lg:backdrop-blur-none">
            <h2 className="text-lg font-semibold">Downloads</h2>
            {treeSelect.isMobile && isSuperuser && show.seasons.length > 0 && (
              <DataListSectionSelectToggle
                selectMode={treeSelect.mobileSelectMode}
                onToggle={treeSelect.toggle}
              />
            )}
          </div>
          {!treeSelect.isMobile && isSuperuser && show.seasons.length > 0 && (
            <div>
              <SelectionBar
                allChecked={allSeasonsSelected}
                indeterminate={someSeasonsSelected}
                onAllCheckedChange={toggleSelectAllSeasons}
                onDeselectAll={deselectAll}
                summary={
                  hasSelection ? (
                    <>
                      {selectedSeasons.size > 0 && (
                        <>
                          {selectedSeasons.size} season{selectedSeasons.size !== 1 ? "s" : ""}
                        </>
                      )}
                      {selectedSeasons.size > 0 && selectedEpisodes.size > 0 && " · "}
                      {selectedEpisodes.size > 0 && (
                        <>
                          {selectedEpisodes.size} episode{selectedEpisodes.size !== 1 ? "s" : ""}
                        </>
                      )}
                      {hasEpisodeOrSeasonSelection && selectedFiles.size > 0 && " · "}
                      {selectedFiles.size > 0 && (
                        <>
                          {selectedFiles.size} file{selectedFiles.size !== 1 ? "s" : ""}
                        </>
                      )}{" "}
                      selected
                    </>
                  ) : (
                    "Select all seasons"
                  )
                }
                actions={<BulkActionButtons actions={treeBulkActions} />}
              />
            </div>
          )}
          {seasonFilesErrorIds.size > 0 ? (
            <p role="alert" className="text-sm text-muted-foreground">
              Files for {seasonFilesErrorIds.size} expanded season
              {seasonFilesErrorIds.size === 1 ? "" : "s"} could not be loaded.{" "}
              <Button variant="outline" size="sm" onClick={() => void invalidateSeasonFiles()}>
                Retry
              </Button>
            </p>
          ) : null}
          <ShowTreeSection
            show={show}
            isSuperuser={isSuperuser}
            treeRows={treeRows}
            allSelectedTreeIds={allSelectedTreeIds}
            onToggleTreeRowSelected={toggleTreeRowSelected}
            onToggleSelectAllTreeRows={toggleSelectAllTreeRows}
            mobileShowSelect={treeSelect.selectMode}
            toggleSeason={toggleSeason}
            toggleEpisode={toggleEpisode}
            toggleSeasonSkipped={toggleSeasonSkipped}
            toggleEpisodeSkipped={toggleEpisodeSkipped}
            subtitlesByEpisode={subtitlesByEpisode}
            getEpisodeFiles={getEpisodeFiles}
            seasonHasAllSubtitles={seasonHasAllSubtitles}
            loadSubtitles={loadSubtitles}
            openDeleteModal={openDeleteModal}
          />

          {isSuperuser && (
            <MediaTorrentsSection
              media="show"
              torrents={torrents}
              selection={torrentSelection}
              actions={torrentActions}
              bulkWorking={bulkWorking}
              onDelete={openDeleteModal}
              headingClassName="sticky top-0 z-10 -mx-4 bg-background/90 px-4 py-2 backdrop-blur lg:static lg:mx-0 lg:bg-transparent lg:p-0 lg:backdrop-blur-none"
            />
          )}
        </div>
      </main>
      {treeSelect.isMobile && isSuperuser && (
        <DataListBulkBar<string>
          count={allSelectedTreeIds.size}
          selectedItems={[...allSelectedTreeIds]}
          actions={treeBulkActions}
          onClear={deselectAll}
        />
      )}

      <DeleteConfirmDialog
        dialog={deleteDialog}
        selectedFilesCount={selectedFiles.size}
        selectedTorrentsCount={torrentSelection.selected.size}
        onConfirm={() => void confirmDelete()}
      />
    </>
  );
}
