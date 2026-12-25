"use client";

import * as React from "react";
import dynamic from "next/dynamic";

import { DashboardHeader } from "@/components/dashboard-header";
import { MediaDetailHero } from "@/components/media-detail-hero";
import { MovieFilesSection } from "@/components/movies/movie-files-section";
import { MovieSettingsSheet } from "@/components/movies/movie-settings-sheet";
import { useFeatures } from "@/components/providers/features-provider";
import { useUser } from "@/components/providers/user-provider";
import { DeleteConfirmDialog } from "@/components/shows/delete-confirm-dialog";
import { Badge } from "@/components/ui/badge";
import { PageLoader } from "@/components/ui/page-loader";
import { WatchedMenu, WatchedMenuItems } from "@/components/watchlists/watched-button";
import { useMovieDetail } from "@/hooks/use-movie-detail";
import { useRouteUuid } from "@/lib/use-route-id";
import { getFullyQualifiedMediaName } from "@/lib/utils";

const VideoPlayerDialog = dynamic(
  () => import("@/components/video-player-dialog").then((m) => m.VideoPlayerDialog),
  { ssr: false },
);
// A user who is not an administrator does not load the torrent list.
const MediaTorrentsSection = dynamic(() =>
  import("@/components/torrents/media-torrents-section").then((m) => m.MediaTorrentsSection),
);

function Header({ label }: { label: string }) {
  return (
    <DashboardHeader
      pageHasHeading
      crumbs={[
        { label: "Dashboard", href: "/dashboard" },
        { label: "Movies", href: "/dashboard/movies" },
        { label },
      ]}
    />
  );
}

export default function MovieDetailClientPage() {
  const movieId = useRouteUuid("movieId");
  const { user } = useUser();
  const isSuperuser = !!user?.is_superuser;
  const { streaming } = useFeatures();
  const detail = useMovieDetail(movieId);
  const { movie } = detail;

  if (movieId && detail.bundleQuery.isError) {
    return (
      <>
        <Header label="Error" />
        <main className="p-4 text-destructive">Error loading movie.</main>
      </>
    );
  }

  if (!movieId || !movie) {
    return (
      <>
        <Header label={movieId ? "Loading…" : "Unknown"} />
        <main className="p-4">
          <PageLoader label={movieId ? "Loading movie data…" : undefined} />
        </main>
      </>
    );
  }

  // On mobile the hero has the Play button. On desktop each file row has one.
  const playable = detail.fileRows.find(
    (row) => row.kind === "file" && row.data.file_status === "imported",
  );
  const runtime = movie.runtime
    ? `${Math.floor(movie.runtime / 60)}h ${movie.runtime % 60}m`
    : null;

  return (
    <>
      <Header label={movie.name} />
      <main className="flex w-full flex-col gap-6 p-4">
        <MediaDetailHero
          media={movie}
          mediaType="movie"
          extraBadges={movie.skipped ? <Badge variant="outline">Skipped</Badge> : null}
          metaLine={[movie.year, runtime].filter((part) => part != null).join(" · ")}
          watchedMenu={
            <WatchedMenu>
              <WatchedMenuItems mediaKind="movie" mediaId={movie.id!} />
            </WatchedMenu>
          }
          settings={isSuperuser ? <MovieSettingsSheet movie={movie} /> : null}
          mobilePrimaryAction={
            streaming && playable?.kind === "file" ? (
              <VideoPlayerDialog
                mediaType="movie"
                mediaId={movie.id!}
                fileId={playable.data.id!}
                title={getFullyQualifiedMediaName(movie)}
                buttonVariant="default"
                buttonSize="sm"
                triggerLabel="Play"
              />
            ) : null
          }
        />
        <div className="flex flex-col gap-3">
          <MovieFilesSection movie={movie} detail={detail} isSuperuser={isSuperuser} />
          {isSuperuser && (
            <MediaTorrentsSection
              media="movie"
              torrents={detail.torrents}
              selection={detail.torrentSelection}
              actions={detail.torrentActions}
              bulkWorking={detail.bulkWorking}
              onDelete={detail.deleteDialog.open}
            />
          )}
        </div>
      </main>
      <DeleteConfirmDialog
        dialog={detail.deleteDialog}
        selectedFilesCount={detail.selectedFiles.size}
        selectedTorrentsCount={detail.torrentSelection.selected.size}
        onConfirm={() => void detail.confirmDelete()}
      />
    </>
  );
}
