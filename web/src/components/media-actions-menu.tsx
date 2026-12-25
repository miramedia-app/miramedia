"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle, Search, Trash2, Inbox } from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { DownloadMediaDialog } from "@/components/download-dialogs/download-media-dialog";
import { RequestMediaDialog } from "@/components/request-media-dialog";
import { SubtitleSearchDialog } from "@/components/subtitle-search-dialog";
import { useUser } from "@/components/providers/user-provider";
import { useFeatures } from "@/components/providers/features-provider";
import { conflictReason } from "@/lib/api/error-detail";
import { deleteAMovie } from "@/lib/api/gen/endpoints/movies/movies";
import { deleteAShow } from "@/lib/api/gen/endpoints/shows/shows";
import type { PublicMovie, PublicShow } from "@/lib/api/gen/models";
import { getFullyQualifiedMediaName, cn } from "@/lib/utils";

type Media = PublicMovie | PublicShow;

export function MediaActionsMenu({
  media,
  mediaType,
  before,
  afterSubtitles,
  children,
}: {
  media: Media;
  mediaType: "show" | "movie";
  /** Rendered ahead of Search (first action slot). */
  before?: React.ReactNode;
  afterSubtitles?: React.ReactNode;
  children?: React.ReactNode;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { user } = useUser();
  const { requests: requestsEnabled, subtitles: subtitlesEnabled } = useFeatures();
  const isSuperuser = !!user?.is_superuser;

  // Search dialog
  const [searchOpen, setSearchOpen] = React.useState(false);

  // Delete dialog
  const [deleteOpen, setDeleteOpen] = React.useState(false);
  const [deleteFilesOnDisk, setDeleteFilesOnDisk] = React.useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = React.useState("");
  const [deleting, setDeleting] = React.useState(false);

  const deleteConfirmed = deleteConfirmText.toLowerCase() === "delete";

  function resetDeleteState() {
    setDeleteFilesOnDisk(false);
    setDeleteConfirmText("");
  }

  async function handleDelete() {
    if (!deleteConfirmed) return;
    setDeleting(true);
    try {
      if (mediaType === "show") {
        try {
          await deleteAShow(media.id!, { delete_files_on_disk: deleteFilesOnDisk });
        } catch (err) {
          toast.error(conflictReason(err) ?? "Failed to delete show");
          return;
        }
        toast.success("Show deleted successfully");
        setDeleteOpen(false);
        await queryClient.invalidateQueries({ queryKey: ["shows"] });
        router.push("/dashboard/shows");
      } else {
        try {
          await deleteAMovie(media.id!, { delete_files_on_disk: deleteFilesOnDisk });
        } catch (err) {
          toast.error(conflictReason(err) ?? "Failed to delete movie");
          return;
        }
        toast.success("Movie deleted successfully");
        setDeleteOpen(false);
        await queryClient.invalidateQueries({ queryKey: ["movies"] });
        router.push("/dashboard/movies");
      }
    } finally {
      setDeleting(false);
    }
  }

  return (
    <div className="flex items-center gap-2">
      {before}
      {isSuperuser && (
        <>
          <Button variant="outline" size="sm" onClick={() => setSearchOpen(true)}>
            <Search className="h-4 w-4" />
            Search
          </Button>
          {searchOpen && (
            <DownloadMediaDialog
              open={searchOpen}
              onOpenChange={setSearchOpen}
              mediaType={mediaType}
              media={media}
            />
          )}

          {subtitlesEnabled &&
            (mediaType === "show" ? (
              <SubtitleSearchDialog
                mode="show"
                showId={media.id ?? ""}
                showName={getFullyQualifiedMediaName(media)}
                hasAllSubtitles={false}
                triggerLabel="Subtitles"
                onUpdate={() => void queryClient.invalidateQueries({ queryKey: ["subtitles"] })}
              />
            ) : (
              <SubtitleSearchDialog
                mode="movie"
                movieId={media.id ?? ""}
                label={getFullyQualifiedMediaName(media)}
                hasSubtitles={false}
                triggerLabel="Subtitles"
                onUpdate={() => void queryClient.invalidateQueries({ queryKey: ["subtitles"] })}
              />
            ))}
        </>
      )}

      {afterSubtitles}

      {isSuperuser && (
        <>
          {children}

          <AlertDialog
            open={deleteOpen}
            onOpenChange={(o) => {
              setDeleteOpen(o);
              if (!o) resetDeleteState();
            }}
          >
            <AlertDialogTrigger
              className={cn(
                buttonVariants({ variant: "destructive", size: "sm" }),
                "border-destructive/30",
              )}
            >
              <Trash2 className="h-4 w-4" />
              Delete
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Delete — {getFullyQualifiedMediaName(media)}</AlertDialogTitle>
                <AlertDialogDescription>
                  This action cannot be undone. This will permanently delete{" "}
                  <strong>{getFullyQualifiedMediaName(media)}</strong> and all associated data.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <div className="flex flex-col gap-4 py-4">
                <div className="flex items-center space-x-2">
                  <Checkbox
                    id="ma-delete-files"
                    checked={deleteFilesOnDisk}
                    onCheckedChange={(v) => setDeleteFilesOnDisk(v === true)}
                  />
                  <Label htmlFor="ma-delete-files" className="text-sm leading-none font-medium">
                    Also delete files on disk
                  </Label>
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="ma-delete-confirm" className="text-sm">
                    Type <strong>delete</strong> to confirm
                  </Label>
                  <Input
                    id="ma-delete-confirm"
                    value={deleteConfirmText}
                    onChange={(e) => setDeleteConfirmText(e.target.value)}
                    placeholder="delete"
                    autoComplete="off"
                  />
                </div>
              </div>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <Button
                  variant="destructive"
                  onClick={handleDelete}
                  disabled={!deleteConfirmed || deleting}
                >
                  {deleting && <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />}
                  Delete
                </Button>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </>
      )}

      {requestsEnabled && !isSuperuser && (
        <RequestMediaDialog
          mediaType={mediaType}
          title={getFullyQualifiedMediaName(media)}
          externalId={String(media.external_id)}
          metadataProvider={media.metadata_provider}
          movieId={mediaType === "movie" ? media.id : undefined}
          showId={mediaType === "show" ? media.id : undefined}
          variant="outline"
          size="sm"
        >
          <Inbox className="h-4 w-4" />
          Request
        </RequestMediaDialog>
      )}
    </div>
  );
}

// silence unused import in some configurations
void cn;
