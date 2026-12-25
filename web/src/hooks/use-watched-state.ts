"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import * as playbackApi from "@/lib/api/gen/endpoints/playback/playback";
import type {
  MediaKind,
  SeasonWatchStateUpdate,
  ShowWatchStateUpdate,
  WatchState,
  WatchStateUpdate,
} from "@/lib/api/gen/models";

const WATCHED_AGGREGATE_KEYS = [
  ["playback", "watch-next"],
  ["playback", "continue"],
  ["watchlists"],
] as const;

export const WATCHED_CACHE_KEYS = [["playback", "watched"], ...WATCHED_AGGREGATE_KEYS] as const;

export function watchedQueryKey(mediaKind: MediaKind, mediaId: string) {
  return ["playback", "watched", mediaKind, mediaId] as const;
}

export async function invalidateWatchedCaches(queryClient: QueryClient) {
  await Promise.all(
    WATCHED_CACHE_KEYS.map((queryKey) => queryClient.invalidateQueries({ queryKey })),
  );
}

export async function invalidateWatchedItem(
  queryClient: QueryClient,
  mediaKind: MediaKind,
  mediaId: string,
) {
  await Promise.all(
    [watchedQueryKey(mediaKind, mediaId), ...WATCHED_AGGREGATE_KEYS].map((queryKey) =>
      queryClient.invalidateQueries({ queryKey }),
    ),
  );
}

export function applyOptimisticWatched(
  previous: WatchState | undefined,
  watched: boolean,
  variables: Pick<WatchStateUpdate, "media_kind" | "media_id">,
): WatchState {
  return {
    media_kind: variables.media_kind,
    media_id: variables.media_id,
    watched,
    play_count: watched ? Math.max(1, previous?.play_count ?? 0) : (previous?.play_count ?? 0),
    source: "manual",
    watched_at: watched ? (previous?.watched_at ?? new Date().toISOString()) : null,
  };
}

export function setWatchedState(body: WatchStateUpdate): Promise<WatchState> {
  return playbackApi.setWatched(body);
}

export async function setSeasonWatched(
  body: Omit<SeasonWatchStateUpdate, "include_specials">,
): Promise<void> {
  await playbackApi.setSeasonWatched({ ...body, include_specials: false });
}

export async function setShowWatched(
  body: Omit<ShowWatchStateUpdate, "include_specials">,
): Promise<void> {
  await playbackApi.setShowWatched({ ...body, include_specials: false });
}

export async function clearViewingActivity(): Promise<void> {
  await playbackApi.deleteViewingState();
}

export function buildSetWatchedMutationOptions(queryClient: QueryClient) {
  return {
    mutationFn: setWatchedState,
    onMutate: async (variables: WatchStateUpdate) => {
      const key = watchedQueryKey(variables.media_kind, variables.media_id);
      await queryClient.cancelQueries({ queryKey: key });
      const previous = queryClient.getQueryData<WatchState>(key);
      queryClient.setQueryData(key, applyOptimisticWatched(previous, variables.watched, variables));
      return { previous, key };
    },
    onError: (
      _error: unknown,
      _variables: WatchStateUpdate,
      context: { previous?: WatchState; key: ReturnType<typeof watchedQueryKey> } | undefined,
    ) => {
      if (context) {
        queryClient.setQueryData(context.key, context.previous);
      }
      toast.error("Failed to update watched status");
    },
    onSuccess: (_data: WatchState, variables: WatchStateUpdate) => {
      toast.success(variables.watched ? "Marked as watched" : "Marked as unwatched");
    },
    onSettled: async (
      _data: WatchState | undefined,
      _error: unknown,
      variables: WatchStateUpdate,
      _context: { previous?: WatchState; key: ReturnType<typeof watchedQueryKey> } | undefined,
    ) => {
      await invalidateWatchedItem(queryClient, variables.media_kind, variables.media_id);
    },
  };
}

export function useWatchedState(mediaKind: MediaKind, mediaId: string, enabled = true) {
  return useQuery({
    queryKey: watchedQueryKey(mediaKind, mediaId),
    queryFn: ({ signal }) =>
      playbackApi.getWatched({ media_kind: mediaKind, media_id: mediaId }, { signal }),
    enabled: enabled && !!mediaId,
    staleTime: 30_000,
  });
}

export function useSetWatched() {
  const queryClient = useQueryClient();
  return useMutation(buildSetWatchedMutationOptions(queryClient));
}

/** Remove the manual mark. The state then follows the playback of the user again. */
export function useClearWatchedOverride() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: Pick<WatchStateUpdate, "media_kind" | "media_id">) =>
      playbackApi.clearWatchedOverride(variables),
    onSuccess: (state) => {
      toast.success(`Manual status cleared: ${state.watched ? "watched" : "unwatched"}`);
    },
    onError: () => {
      toast.error("Failed to clear the manual status");
    },
    onSettled: async (_data, _error, variables) => {
      await invalidateWatchedItem(queryClient, variables.media_kind, variables.media_id);
    },
  });
}

export function useSetSeasonWatched() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: setSeasonWatched,
    onSuccess: (_data, variables) => {
      toast.success(variables.watched ? "Season marked as watched" : "Season marked as unwatched");
    },
    onError: () => {
      toast.error("Failed to update season watched status");
    },
    onSettled: async () => {
      await invalidateWatchedCaches(queryClient);
    },
  });
}

export function useSetShowWatched() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: setShowWatched,
    onSuccess: (_data, variables) => {
      toast.success(variables.watched ? "Show marked as watched" : "Show marked as unwatched");
    },
    onError: () => {
      toast.error("Failed to update show watched status");
    },
    onSettled: async () => {
      await invalidateWatchedCaches(queryClient);
    },
  });
}

export function useClearViewingActivity() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: clearViewingActivity,
    onSuccess: async () => {
      toast.success("Viewing activity cleared");
      await invalidateWatchedCaches(queryClient);
      await queryClient.invalidateQueries({ queryKey: ["playback", "progress"] });
    },
    onError: () => {
      toast.error("Failed to clear viewing activity");
    },
  });
}
