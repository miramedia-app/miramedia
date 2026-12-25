"use client";

import * as React from "react";
import { toast } from "sonner";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Captions, CaptionsOff, Loader2 } from "lucide-react";
import { ApiError } from "@/lib/api/fetch";
import {
  getEpisodeSubtitleStatus,
  getMovieSubtitleStatus,
  getShowSubtitleStatus,
  searchEpisodeSubtitles,
  searchMovieSubtitles,
} from "@/lib/api/gen/endpoints/subtitles/subtitles";
import type {
  EpisodeSubtitleStatus,
  SubtitleSearchResponse,
  SubtitleStatus,
} from "@/lib/api/gen/models";
import {
  runSubtitleSearchBatch,
  subtitleBatchNotices,
  subtitleSearchHit,
  type SubtitleBatchNotice,
  type SubtitleSearchHit,
} from "@/lib/subtitle-search-batch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { languageName } from "@/lib/languages";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

type EpisodeMode = {
  mode: "episode";
  episodeId: string;
  label: string;
  hasSubtitles: boolean;
  onUpdate?: () => void;
};

type ShowMode = {
  mode: "show";
  showId: string;
  showName: string;
  /** When set, scopes the dialog to a single season. */
  seasonNumber?: number;
  hasAllSubtitles: boolean;
  onUpdate?: () => void;
};

type MovieMode = {
  mode: "movie";
  movieId: string;
  label: string;
  hasSubtitles: boolean;
  onUpdate?: () => void;
};

/** When set, the trigger renders as a labelled button instead of an icon. */
type TriggerOpts = { triggerLabel?: string };

type Props = (EpisodeMode | ShowMode | MovieMode) & TriggerOpts;

function loadEpisodeStatus(episodeId: string, signal?: AbortSignal): Promise<SubtitleStatus> {
  return getEpisodeSubtitleStatus(episodeId, { signal });
}

function loadMovieStatus(movieId: string, signal?: AbortSignal): Promise<SubtitleStatus> {
  return getMovieSubtitleStatus(movieId, { signal });
}

async function loadShowStatus(
  showId: string,
  seasonNumber?: number,
  signal?: AbortSignal,
): Promise<EpisodeSubtitleStatus[]> {
  const data = await getShowSubtitleStatus(
    showId,
    seasonNumber !== undefined ? { season_number: seasonNumber } : {},
    { signal },
  );
  return data.episodes ?? [];
}

/** An HTTP failure is a miss (null). A transport failure still throws. */
async function searchHit(
  search: () => Promise<SubtitleSearchResponse>,
): Promise<SubtitleSearchHit | null> {
  try {
    return subtitleSearchHit(await search());
  } catch (err) {
    if (err instanceof ApiError) return null;
    throw err;
  }
}

function searchEpisode(episodeId: string): Promise<SubtitleSearchHit | null> {
  return searchHit(() => searchEpisodeSubtitles(episodeId));
}

function searchMovie(movieId: string): Promise<SubtitleSearchHit | null> {
  return searchHit(() => searchMovieSubtitles(movieId));
}

// Concurrency cap for season-wide subtitle searches. Backend providers can
// rate-limit, and the search hits external HTTP regardless. 5 in flight
// keeps things snappy without overwhelming.
const SEARCH_CONCURRENCY = 5;
const EMPTY_EPISODES: EpisodeSubtitleStatus[] = [];

export function SubtitleSearchDialog(props: Props) {
  const queryClient = useQueryClient();
  const [open, setOpen] = React.useState(false);
  const [isSearching, setIsSearching] = React.useState(false);
  const [seasonProgress, setSeasonProgress] = React.useState("");

  const iconHasSubs = props.mode === "show" ? props.hasAllSubtitles : props.hasSubtitles;

  // React Query handles dedup/caching/refetch. Each mode has its own key so
  // reopening the dialog reuses cached status until invalidated.
  const itemQuery = useQuery({
    queryKey:
      props.mode === "episode"
        ? ["subtitles", "episode", props.episodeId]
        : props.mode === "movie"
          ? ["subtitles", "movie", props.movieId]
          : ["subtitles", "noop"],
    queryFn: async ({ signal }) => {
      if (props.mode === "episode") return await loadEpisodeStatus(props.episodeId, signal);
      if (props.mode === "movie") return await loadMovieStatus(props.movieId, signal);
      return null;
    },
    enabled: open && props.mode !== "show",
    staleTime: 30 * 1000,
  });

  const showQuery = useQuery({
    queryKey:
      props.mode === "show"
        ? ["subtitles", "show", props.showId, props.seasonNumber ?? "all"]
        : ["subtitles", "noop"],
    queryFn: async ({ signal }) => {
      if (props.mode !== "show") return [];
      return await loadShowStatus(props.showId, props.seasonNumber, signal);
    },
    enabled: open && props.mode === "show",
    staleTime: 30 * 1000,
  });

  const isLoadingStatus = props.mode === "show" ? showQuery.isLoading : itemQuery.isLoading;
  const loadError = (props.mode === "show" ? showQuery.isError : itemQuery.isError)
    ? "Failed to load subtitle status"
    : null;
  const status = itemQuery.data ?? null;
  // Stable empty-array fallback so dependent useMemos don't see fresh
  // identity per render while the query is loading.
  const showEpisodes = showQuery.data ?? EMPTY_EPISODES;

  function notifyUpdate() {
    props.onUpdate?.();
    void queryClient.invalidateQueries({ queryKey: ["subtitles"] });
  }

  function publishSubtitleBatchNotice(notice: SubtitleBatchNotice) {
    if (notice.level === "success") toast.success(notice.message);
    else if (notice.level === "info") toast.info(notice.message);
    else if (notice.level === "warning") toast.warning(notice.message);
    else toast.error(notice.message);
  }

  async function handleSearch() {
    setIsSearching(true);
    try {
      let result: SubtitleSearchHit | null = null;
      if (props.mode === "episode") {
        result = await searchEpisode(props.episodeId);
      } else if (props.mode === "movie") {
        result = await searchMovie(props.movieId);
      }
      if (!result) {
        toast.error("Subtitle search request failed.");
        return;
      }
      if (result.count > 0) {
        toast.success(`Downloaded subtitles: ${result.downloaded.map(languageName).join(", ")}`);
      } else {
        toast.info("No subtitles found. Check system logs for details.");
      }
      await itemQuery.refetch();
      notifyUpdate();
    } catch {
      toast.error("Subtitle search failed.");
    } finally {
      setIsSearching(false);
    }
  }

  async function handleSearchAllMissing() {
    if (props.mode !== "show") return;
    setIsSearching(true);
    try {
      const missing = showEpisodes.filter(
        (ep) => ep.downloaded && ep.status.missing_languages.length > 0,
      );
      if (missing.length === 0) {
        toast.info("All downloaded episodes already have subtitles.");
        return;
      }
      // Bounded concurrency — many providers + many episodes would otherwise
      // fan out hundreds of requests at once.
      const counts = await runSubtitleSearchBatch(missing, (ep) => searchEpisode(ep.episode_id), {
        concurrency: SEARCH_CONCURRENCY,
        onProgress: (started, total) => {
          setSeasonProgress(`Searching ${started}/${total} episodes...`);
        },
      });
      setSeasonProgress("Refreshing status...");
      let refreshFailed = false;
      try {
        const refreshed = await showQuery.refetch();
        refreshFailed = refreshed.isError;
      } catch {
        refreshFailed = true;
      }
      for (const notice of subtitleBatchNotices(counts, refreshFailed)) {
        publishSubtitleBatchNotice(notice);
      }
      notifyUpdate();
    } catch {
      toast.error("Subtitle search failed.");
    } finally {
      setSeasonProgress("");
      setIsSearching(false);
    }
  }

  function handleOpenChange(val: boolean) {
    setOpen(val);
  }

  const scopedToSeason = props.mode === "show" && props.seasonNumber !== undefined;
  const downloadedEpisodes = React.useMemo(
    () =>
      props.mode === "show"
        ? [...showEpisodes]
            .filter((ep) => ep.downloaded)
            .sort(
              (a, b) => a.season_number - b.season_number || a.episode_number - b.episode_number,
            )
        : [],
    [props.mode, showEpisodes],
  );

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      {props.triggerLabel ? (
        <DialogTrigger render={<Button variant="outline" size="sm" />}>
          <Captions className="h-4 w-4" />
          {props.triggerLabel}
        </DialogTrigger>
      ) : (
        <DialogTrigger
          render={
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground"
              title="Subtitles"
            />
          }
        >
          {iconHasSubs ? (
            <Captions className="h-3.5 w-3.5" />
          ) : (
            <CaptionsOff className="h-3.5 w-3.5" />
          )}
        </DialogTrigger>
      )}
      <DialogContent className="max-h-[80vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {props.mode === "show"
              ? props.seasonNumber !== undefined
                ? `Subtitles — Season ${props.seasonNumber}`
                : `Subtitles — ${props.showName}`
              : `Subtitles — ${props.label}`}
          </DialogTitle>
          <DialogDescription>
            {props.mode === "show"
              ? "Manage subtitles for all downloaded episodes."
              : "View subtitle status and search for missing subtitles."}
          </DialogDescription>
        </DialogHeader>

        {isLoadingStatus ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : loadError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground"
          >
            {loadError}
            <Button
              variant="outline"
              size="sm"
              onClick={() => void (props.mode === "show" ? showQuery : itemQuery).refetch()}
            >
              Retry
            </Button>
          </div>
        ) : props.mode !== "show" ? (
          status ? (
            <>
              <div className="flex flex-col gap-4">
                {status.available_languages.length > 0 && (
                  <div>
                    <p className="mb-2 text-sm font-medium">Available</p>
                    <div className="flex flex-wrap gap-1.5">
                      {status.available_languages.map((lang) => (
                        <Badge key={lang} variant="secondary">
                          {languageName(lang)}
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}
                {status.missing_languages.length > 0 && (
                  <div>
                    <p className="mb-2 text-sm font-medium">Missing</p>
                    <div className="flex flex-wrap gap-1.5">
                      {status.missing_languages.map((lang) => (
                        <Badge key={lang} variant="outline">
                          {languageName(lang)}
                        </Badge>
                      ))}
                    </div>
                  </div>
                )}
                {status.desired_languages.length === 0 && (
                  <p className="text-sm text-muted-foreground">
                    No desired subtitle languages configured. Configure them in system settings.
                  </p>
                )}
              </div>
              <div className="mt-4">
                <Button onClick={handleSearch} disabled={isSearching}>
                  {isSearching ? (
                    <>
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      Searching...
                    </>
                  ) : (
                    "Search & Download"
                  )}
                </Button>
              </div>
            </>
          ) : (
            <p className="text-sm text-muted-foreground">Could not load subtitle status.</p>
          )
        ) : downloadedEpisodes.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {scopedToSeason
              ? "No downloaded episodes in this season."
              : "No downloaded episodes for this show."}
          </p>
        ) : (
          <>
            <div className="flex flex-col gap-2">
              {downloadedEpisodes.map((ep) => {
                const s = ep.status;
                const ok = s.missing_languages.length === 0 && s.available_languages.length > 0;
                const epLabel = scopedToSeason
                  ? `E${String(ep.episode_number).padStart(2, "0")}`
                  : `S${String(ep.season_number).padStart(2, "0")}E${String(ep.episode_number).padStart(2, "0")}`;
                return (
                  <div
                    key={ep.episode_id}
                    className="flex items-center gap-3 rounded-lg px-3 py-2 hover:bg-muted/30"
                  >
                    <span className="w-14 shrink-0 font-mono text-xs text-muted-foreground">
                      {epLabel}
                    </span>
                    <span className="flex-1 truncate text-sm">{ep.title}</span>
                    {ok ? (
                      <Captions className="h-4 w-4 text-success" />
                    ) : (
                      <CaptionsOff className="h-4 w-4 text-muted-foreground" />
                    )}
                    <div className="flex flex-wrap gap-1">
                      {s.available_languages.map((lang) => (
                        <Badge key={lang} variant="secondary" className="text-xs">
                          {lang.toUpperCase()}
                        </Badge>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
            <div className="mt-4 flex items-center gap-3">
              <Button onClick={handleSearchAllMissing} disabled={isSearching}>
                {isSearching ? (
                  <>
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    {seasonProgress || "Searching..."}
                  </>
                ) : (
                  "Search All Missing"
                )}
              </Button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
