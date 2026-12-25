"use client";

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { useBulkTorrentActions } from "@/hooks/use-bulk-torrent-actions";
import { useDeleteDialog } from "@/hooks/use-delete-dialog";
import { useTorrentSelection } from "@/hooks/use-torrent-selection";
import { conflictReason } from "@/lib/api/error-detail";
import { ApiError } from "@/lib/api/fetch";
import {
  deleteMovieFile,
  getAMoviesTorrents,
  setMovieSkipped,
} from "@/lib/api/gen/endpoints/movies/movies";
import { deleteMovieSubtitleFile } from "@/lib/api/gen/endpoints/subtitles/subtitles";
import { deleteTorrent } from "@/lib/api/gen/endpoints/torrents/torrents";
import type { PublicMovieFile, SubtitleFile } from "@/lib/api/gen/models";
import { movieDetailBundleQueryOptions } from "@/lib/api/media-queries";
import { bulkMutate } from "@/lib/bulk-mutate";
import { qk } from "@/lib/query-keys";
import { getTorrentStatusString } from "@/lib/utils";

/** One row of the Downloads list: a video or a subtitle of the movie. */
export type MovieFileRow =
  | { kind: "file"; id: string; data: PublicMovieFile }
  | { kind: "subtitle"; id: string; data: SubtitleFile };

const fileKey = (fileId: string) => `file:${fileId}`;
const subtitleKey = (fileName: string) => `sub:${fileName}`;

/** A missing row is a success: the file is already gone. */
async function deleteFile(movieId: string, fileId: string, blockSource?: boolean): Promise<void> {
  try {
    await deleteMovieFile(movieId, fileId, { delete_from_disk: true, block_source: blockSource });
  } catch (err) {
    if (!(err instanceof ApiError && err.status === 404)) throw err;
  }
}

/** The data, the selections, and the actions of the page of one movie. */
export function useMovieDetail(movieId: string | null | undefined) {
  const queryClient = useQueryClient();

  // The bundle has the movie, files, subtitles, and torrents. It is heavy, so
  // it loads again only after an invalidation or a server event.
  const bundleQuery = useQuery({
    ...movieDetailBundleQueryOptions(movieId!),
    enabled: !!movieId,
    staleTime: 30 * 1000,
  });
  const movie = bundleQuery.data?.movie;

  // The progress of a download comes from this small query. It starts with the
  // list of the bundle, and it polls only while a download is active.
  const bundleTorrents = movie?.torrents;
  const torrentsQuery = useQuery({
    queryKey: ["movie", movieId, "torrents", "live"],
    queryFn: async ({ signal }) => (await getAMoviesTorrents(movieId!, { signal })) ?? [],
    enabled: !!movieId && bundleTorrents !== undefined,
    initialData: bundleTorrents,
    initialDataUpdatedAt: () => bundleQuery.dataUpdatedAt,
    staleTime: 5_000,
    refetchInterval: (query) =>
      (query.state.data ?? []).some((t) => getTorrentStatusString(t.status) === "Downloading")
        ? 5000
        : false,
    refetchIntervalInBackground: false,
  });
  const torrents = React.useMemo(
    () => torrentsQuery.data ?? bundleTorrents ?? [],
    [torrentsQuery.data, bundleTorrents],
  );

  const fileRows = React.useMemo<MovieFileRow[]>(
    () => [
      ...(bundleQuery.data?.files ?? []).map((data) => ({
        kind: "file" as const,
        id: fileKey(data.id!),
        data,
      })),
      ...(bundleQuery.data?.subtitles ?? []).map((data) => ({
        kind: "subtitle" as const,
        id: subtitleKey(data.file_name),
        data,
      })),
    ],
    [bundleQuery.data],
  );

  // ── Selection ───────────────────────────────────────────────────────────
  const [selectedFiles, setSelectedFiles] = React.useState<Set<string>>(new Set());
  const clearFiles = React.useCallback(() => setSelectedFiles(new Set()), []);
  const toggleAllFiles = React.useCallback(
    (checked: boolean) => setSelectedFiles(new Set(checked ? fileRows.map((row) => row.id) : [])),
    [fileRows],
  );
  const toggleFile = React.useCallback((id: string) => {
    setSelectedFiles((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);
  const deselectFile = (id: string) =>
    setSelectedFiles((prev) => new Set([...prev].filter((selected) => selected !== id)));
  const torrentSelection = useTorrentSelection(torrents);

  // ── Actions ─────────────────────────────────────────────────────────────
  const [fileWorking, setFileWorking] = React.useState(false);
  const invalidateAll = React.useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["movie", movieId] }),
      queryClient.invalidateQueries({ queryKey: qk.torrents.list() }),
      queryClient.invalidateQueries({ queryKey: qk.movies.all }),
      queryClient.invalidateQueries({ queryKey: ["dashboard", "summary"] }),
    ]);
  }, [queryClient, movieId]);
  const torrentActions = useBulkTorrentActions(invalidateAll);
  const deleteDialog = useDeleteDialog();

  const setSkipped = React.useCallback(
    async (skipped: boolean) => {
      setFileWorking(true);
      try {
        try {
          await setMovieSkipped(movieId!, { skipped });
        } catch {
          toast.error("Failed to update skip status");
          return;
        }
        toast.success(skipped ? "Movie marked as skipped" : "Movie marked as wanted");
        await invalidateAll();
      } finally {
        setFileWorking(false);
      }
    },
    [movieId, invalidateAll],
  );

  async function deleteSelectedFiles() {
    setFileWorking(true);
    try {
      const deleteOne = async (key: string) => {
        if (key.startsWith("sub:")) {
          await deleteMovieSubtitleFile(movieId!, { file_name: key.slice(4) });
        } else await deleteFile(movieId!, key.slice(5));
      };
      // One at a time: each delete needs the same movie lock.
      const { ok, failed, failedItems, firstError } = await bulkMutate(
        [...selectedFiles],
        deleteOne,
        1,
      );
      const description = conflictReason(firstError);
      if (failed === 0) toast.success(`${ok} file${ok !== 1 ? "s" : ""} deleted`);
      else if (ok === 0) toast.error("Failed to delete some files", { description });
      else toast.warning(`${ok} deleted, ${failed} failed`, { description });
      setSelectedFiles(new Set(failedItems));
    } finally {
      setFileWorking(false);
    }
  }

  /** Delete the target of the dialog. The dialog stays open after a failure. */
  async function confirmDelete() {
    const { target, confirmed, blockSource, setDeleting, close } = deleteDialog;
    if (!confirmed || !target || !movieId) return;
    setDeleting(true);
    try {
      if (target.type === "file") {
        try {
          await deleteFile(movieId, target.fileId, blockSource);
        } catch (err) {
          toast.error(conflictReason(err) ?? "Failed to delete file");
          return;
        }
        toast.success("File deleted");
        deselectFile(fileKey(target.fileId));
      } else if (target.type === "movie-subtitle") {
        try {
          await deleteMovieSubtitleFile(movieId, { file_name: target.fileName });
        } catch {
          toast.error("Failed to delete subtitle");
          return;
        }
        toast.success("Subtitle deleted");
        deselectFile(subtitleKey(target.fileName));
      } else if (target.type === "torrent") {
        try {
          await deleteTorrent(target.torrentId);
        } catch {
          toast.error("Failed to delete torrent");
          return;
        }
        toast.success("Torrent deleted");
      } else if (target.type === "bulk-files") {
        await deleteSelectedFiles();
      } else if (target.type === "bulk-torrents") {
        await torrentActions.remove(torrentSelection.selectedIds, {
          onResult: ({ failedItems }) => torrentSelection.setSelected(new Set(failedItems)),
        });
      }
      await invalidateAll();
      close();
    } finally {
      setDeleting(false);
    }
  }

  return {
    bundleQuery,
    movie,
    fileRows,
    torrents,
    selectedFiles,
    clearFiles,
    toggleAllFiles,
    toggleFile,
    torrentSelection,
    torrentActions,
    bulkWorking: torrentActions.bulkWorking || fileWorking,
    setSkipped,
    deleteDialog,
    confirmDelete,
  };
}

export type MovieDetailState = ReturnType<typeof useMovieDetail>;
