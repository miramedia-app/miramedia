"use client";

import * as React from "react";
import { LoaderCircle, Search as SearchIcon } from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { useQualityCodecOptions } from "@/hooks/use-quality-codec-options";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  AcquisitionExplanation,
  type ExplanationTarget,
} from "@/components/acquisition/acquisition-explanation";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { MetaPill } from "@/components/ui/type-pill";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Checkbox } from "@/components/ui/checkbox";
import {
  confirmFlaggedTitle,
  isFlaggedTitleError,
} from "@/components/torrents/confirm-flagged-title";
import { useFeatures } from "@/components/providers/features-provider";
import { ApiError } from "@/lib/api/fetch";
import {
  downloadTorrentUnified,
  reviewFlaggedDownload,
} from "@/lib/api/gen/endpoints/torrents/torrents";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { createManagedEventSource, type ManagedEventSource } from "@/lib/managed-event-source";
import { createRunGenerationGuard } from "@/lib/run-generation";
import { getTorrentQualityString } from "@/lib/utils";
import type {
  IndexerQueryResult,
  Movie,
  PublicMovie,
  PublicShow,
  ReleasePreviewChunk,
  SearchStreamChunk,
  Show,
} from "@/lib/api/gen/models";

import {
  createReleaseSearch,
  previewHits,
  seenAge,
  selectedRelease,
  type SearchHit,
} from "@/lib/release-search";
import { emptyFilters, ReleaseFilters } from "./release-filters";

type Media = Show | Movie | PublicShow | PublicMovie;

function seedLabel(hit: SearchHit) {
  if (hit.usenet) return "N/A";
  if ("flags" in hit) {
    if (!Array.isArray(hit.flags)) return "—";
    const estimates = hit.flags.filter(
      (flag) => typeof flag === "string" && flag.startsWith("estimated-seeders"),
    );
    if (estimates.length) {
      // The adapter emits one canonical count in the PostgreSQL integer range.
      const count = /^estimated-seeders:(0|[1-9][0-9]{0,9})$/.exec(estimates[0])?.[1];
      return estimates.length === 1 && count !== undefined && Number(count) <= 2_147_483_647
        ? "Estimated"
        : "—";
    }
  }
  return hit.seeders ?? "—";
}

const EPISODE_RELEASE_PATTERNS = [
  /s\d{1,2}e\d{1,2}/i,
  /\d{1,2}x\d{1,2}/i,
  /\be\d{1,2}\b/i,
  /e\d{1,2}-e?\d{1,2}/i,
  /vol\.?\s?\d+/i,
];

function FilterChips({
  label,
  options,
  selected,
  onToggle,
}: {
  label: string;
  options: string[];
  selected: string[];
  onToggle: (value: string) => void;
}) {
  if (options.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
        {label}
      </span>
      <div className="flex flex-wrap gap-1.5">
        {options.map((opt) => {
          const active = selected.includes(opt);
          return (
            <Button
              key={opt}
              type="button"
              size="sm"
              variant={active ? "default" : "outline"}
              className="h-7"
              onClick={() => onToggle(opt)}
            >
              {opt}
            </Button>
          );
        })}
      </div>
    </div>
  );
}

export function DownloadMediaDialog({
  open,
  onOpenChange,
  mediaType,
  media,
  seasonNumber: initialSeasonNumber,
  episodeNumber,
  selectedSeasons,
  selectedEpisodes,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mediaType: "show" | "movie";
  media: Media;
  seasonNumber?: number;
  episodeNumber?: number;
  selectedSeasons?: number[];
  selectedEpisodes?: { seasonNumber: number; episodeNumber: number }[];
}) {
  const queryClient = useQueryClient();
  const { usenet } = useFeatures();
  const isShow = mediaType === "show";
  const isMultiSeason = !!selectedSeasons && selectedSeasons.length > 0;
  const isMultiEpisode = !!selectedEpisodes && selectedEpisodes.length > 0;
  const isSingleEpisode = isShow && episodeNumber != null && !isMultiSeason && !isMultiEpisode;
  const episodeLabel =
    isSingleEpisode && initialSeasonNumber != null
      ? `S${String(initialSeasonNumber).padStart(2, "0")}E${String(episodeNumber).padStart(2, "0")}`
      : "";

  const [seasonNumber, setSeasonNumber] = React.useState(initialSeasonNumber ?? 1);
  const [useCustomQuery, setUseCustomQuery] = React.useState(false);
  const [queryOverride, setQueryOverride] = React.useState("");
  // A score report and its recovery must use the scope of the displayed results.
  const [resultsTarget, setResultsTarget] = React.useState<ExplanationTarget | null>(null);
  // A custom query without an episode can return a different season.
  const resultsSeason =
    resultsTarget?.query && resultsTarget.episode_number == null
      ? null
      : resultsTarget?.season_number;
  // Diagnose explains one search. A selection of several items runs several.
  const explanationTarget: ExplanationTarget | null =
    !media.id || isMultiSeason || isMultiEpisode
      ? null
      : {
          context: mediaType,
          media_id: media.id,
          query: (useCustomQuery && queryOverride.trim()) || null,
          ...(isShow
            ? {
                season_number: seasonNumber,
                episode_number: isSingleEpisode ? episodeNumber : null,
              }
            : {}),
        };
  const [isLoading, setIsLoading] = React.useState(false);
  const [results, setResults] = React.useState<SearchHit[] | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [variant, setVariant] = React.useState("");
  const [localFilters, setLocalFilters] = React.useState(emptyFilters);
  const [downloading, setDownloading] = React.useState(false);
  const pressed = React.useRef<IndexerQueryResult | null>(null);

  // Search filters (narrow what the indexer returns). Quality of the saved
  // file is auto-detected on download — not chosen here.
  const [searchQualities, setSearchQualities] = React.useState<string[]>([]);
  const [searchCodecs, setSearchCodecs] = React.useState<string[]>([]);

  const advancedMode = useCustomQuery;

  const optionsQuery = useQualityCodecOptions();
  const qualityOptionNames = React.useMemo(
    () =>
      (optionsQuery.data?.qualityOptions ?? [])
        .filter((o) => o.enabled !== false)
        .map((o) => o.name),
    [optionsQuery.data?.qualityOptions],
  );
  const codecOptionNames = React.useMemo(
    () =>
      (optionsQuery.data?.codecOptions ?? []).filter((o) => o.enabled !== false).map((o) => o.name),
    [optionsQuery.data?.codecOptions],
  );

  function toggleIn(list: string[], value: string): string[] {
    return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
  }

  function isEpisodeRelease(title: string) {
    return EPISODE_RELEASE_PATTERNS.some((rx) => rx.test(title.toLowerCase()));
  }

  function matchesEpisode(
    t: SearchHit,
    seasonNumber: number | undefined,
    episodeNumber: number,
  ): boolean {
    // Keep when the result's episode list explicitly includes the wanted
    // episode (single-episode release), or when it has no episode info but
    // covers the right season (season pack containing the episode).
    const eps = (t.episode ?? []) as number[];
    if (eps.length > 0) {
      return eps.includes(episodeNumber);
    }
    const seasons = (t.season ?? []) as number[];
    if (seasonNumber == null) {
      return seasons.length === 0;
    }
    return seasons.length === 0 || seasons.includes(seasonNumber);
  }

  const qualityParam = searchQualities.length > 0 ? searchQualities : undefined;
  const codecParam = searchCodecs.length > 0 ? searchCodecs : undefined;

  // Cancel handle for any in-flight SSE streams so navigating away or
  // re-triggering search aborts the prior streams cleanly.
  const streamControllersRef = React.useRef<ManagedEventSource[]>([]);

  // Closing a stream now settles its promise (`onAbort`), so an abandoned
  // `search()` resumes in a microtask *after* its replacement already called
  // `setIsLoading(true)`. Every settle-time side effect is therefore stamped
  // with the run's generation and skipped once it is no longer current.
  const searchRunRef = React.useRef(createRunGenerationGuard());

  function streamSearch(
    queryParams: Record<string, string | number | undefined>,
    onChunk: (chunk: SearchHit[] | null) => void,
  ): Promise<void> {
    const apiBase = process.env.NEXT_PUBLIC_API_URL || "";
    const url = new URL(`${apiBase}/api/v1/torrents/search/stream`, window.location.origin);
    for (const [k, v] of Object.entries(queryParams)) {
      if (v != null) url.searchParams.set(k, String(v));
    }
    for (const [key, value] of Object.entries(localFilters)) {
      if (value.trim()) url.searchParams.set(key, value.trim());
    }
    if (qualityParam) {
      for (const q of qualityParam) url.searchParams.append("quality", q);
    }
    if (codecParam) {
      for (const c of codecParam) url.searchParams.append("codec", c);
    }
    return new Promise<void>((resolve, reject) => {
      // EventSource fires onerror on TRANSIENT reconnects too (readyState
      // CONNECTING), not only terminal failures. The primitive finishes
      // immediately only when the browser has terminally given up (CLOSED);
      // otherwise it lets the stream auto-reconnect and waits for `done`,
      // capping the wait (10s) so a truly-down server can't hang the search.
      const handle: ManagedEventSource = createManagedEventSource(url.toString(), {
        withCredentials: true,
        timeoutMs: 10000,
        doneEvent: "done",
        events: {
          open: () => onChunk(null),
          results: (ev) => {
            try {
              onChunk((JSON.parse(ev.data) as SearchStreamChunk).results);
            } catch {
              reject(new Error("Could not read live search results."));
            }
          },
          preview: (ev) => {
            try {
              onChunk(previewHits((JSON.parse(ev.data) as ReleasePreviewChunk).results));
            } catch {
              // A malformed optional preview must not stop live search.
            }
          },
          invalid_filter: (ev) => {
            try {
              reject(new Error((JSON.parse(ev.data) as { message: string }).message));
            } catch {
              reject(new Error("Check the local filters."));
            }
          },
        },
        onDone: (outcome) => {
          streamControllersRef.current = streamControllersRef.current.filter((x) => x !== handle);
          if (outcome === "completed") resolve();
          else reject(new Error("Search interrupted. Refresh to try again."));
        },
        // A caller-initiated `close()` (re-running the search, unmount, or
        // freeing the connection slot before a download POST) is not a
        // terminal outcome, so `onDone` never fires for it. Resolve — never
        // reject — so `search()`'s `finally { setIsLoading(false) }` runs and
        // the dialog can't be pinned in the loading state.
        onAbort: () => {
          streamControllersRef.current = streamControllersRef.current.filter((x) => x !== handle);
          resolve();
        },
      });
      streamControllersRef.current.push(handle);
    });
  }

  async function search() {
    // Stamp this run first, so the prior run's continuation — which the
    // `close()` calls below are about to resume — no longer owns the
    // generation and skips its toast and its `setIsLoading(false)`.
    const generation = searchRunRef.current.begin();
    pressed.current = null;

    // Abort any in-flight streams from a prior search.
    for (const es of streamControllersRef.current) es.close();
    streamControllersRef.current = [];

    setIsLoading(true);
    setError(null);
    setResults([]);
    setResultsTarget(explanationTarget);

    const run = createReleaseSearch();
    let allResults: SearchHit[] = [];
    let nextStream = 0;
    const stream = (
      params: Record<string, string | number | undefined>,
      filter?: (t: SearchHit) => boolean,
    ) => {
      const index = nextStream++;
      return streamSearch({ ...params, search_scope: run.scope }, (chunk) => {
        if (!searchRunRef.current.owns(generation)) return;
        allResults = run.update(index, chunk && filter ? chunk.filter(filter) : chunk);
        setResults(allResults);
      });
    };

    try {
      if (isMultiSeason && selectedSeasons) {
        toast.info(`Searching torrents for seasons: ${selectedSeasons.join(", ")}`);
        await Promise.all(
          selectedSeasons.map((sn) =>
            stream(
              {
                media_type: "show",
                media_id: media.id!,
                season_number: sn,
              },
              (t) => !isEpisodeRelease(t.title),
            ),
          ),
        );
      } else if (isMultiEpisode && selectedEpisodes) {
        toast.info(`Searching torrents for ${selectedEpisodes.length} episodes...`);
        await Promise.all(
          selectedEpisodes.map((ep) =>
            stream({
              media_type: "show",
              media_id: media.id!,
              season_number: ep.seasonNumber,
              episode_number: ep.episodeNumber,
            }),
          ),
        );
      } else {
        // When the user picked a specific episode, the backend search
        // pulls the full season (so EZTV's IMDb-ID filter works) and we
        // narrow client-side to the requested episode + matching season
        // packs. Without this filter we leak other episodes from the
        // season into the dialog.
        const targetSeason = isShow && !advancedMode ? seasonNumber : undefined;
        const targetEpisode = isShow ? episodeNumber : undefined;
        const filterForEpisode =
          isShow && !advancedMode && targetEpisode != null
            ? (t: SearchHit) => matchesEpisode(t, targetSeason, targetEpisode)
            : undefined;
        await stream(
          {
            media_type: mediaType,
            media_id: media.id!,
            season_number: targetSeason,
            episode_number: targetEpisode,
            query_override: advancedMode ? queryOverride : undefined,
          },
          filterForEpisode,
        );
      }
      if (searchRunRef.current.owns(generation)) {
        const liveCount = allResults.filter((item) => item.id).length;
        toast.info(`Found ${liveCount} live result${liveCount === 1 ? "" : "s"}.`);
      }
    } catch (e) {
      if (searchRunRef.current.owns(generation)) {
        for (const es of streamControllersRef.current) es.close();
        streamControllersRef.current = [];
        const msg = e instanceof Error ? e.message : "Search failed";
        setError(msg);
        toast.error(msg);
      }
    } finally {
      // Only the newest run may clear the spinner; an abandoned run resuming
      // here would otherwise stop the spinner of the search that replaced it.
      if (searchRunRef.current.owns(generation)) setIsLoading(false);
    }
  }

  // Close any open EventSources on unmount.
  React.useEffect(() => {
    const run = searchRunRef.current;
    return () => {
      // Abandon before closing so the settled search continuation performs no
      // state updates or toasts against the unmounted dialog.
      run.abandon();
      for (const es of streamControllersRef.current) es.close();
      streamControllersRef.current = [];
    };
  }, []);

  async function startDownload(result: IndexerQueryResult, pointerClick: boolean) {
    const selected = selectedRelease(result, pointerClick ? pressed.current : null);
    pressed.current = null;
    setDownloading(true);
    try {
      await downloadTorrent(selected);
    } finally {
      setDownloading(false);
    }
  }

  function refreshAcquisition() {
    void queryClient.invalidateQueries({ queryKey: ["torrents"] });
    void queryClient.invalidateQueries({ queryKey: [isShow ? "show" : "movie", media.id] });
    void queryClient.invalidateQueries({ queryKey: ["imports"] });
  }

  async function downloadTorrent(resultId: string) {
    // Free the SSE connection slot before issuing the POST. Chrome's
    // per-origin HTTP/1.1 connection cap (~6) can starve the POST while a
    // long-running search stream still holds a slot, surfacing as
    // ``TypeError: Failed to fetch`` from the API client.
    //
    // Supersede the search. Closing the dialog invalidates this generation too,
    // so a late title review cannot open a confirmation over a different search.
    const generation = searchRunRef.current.begin();
    const current = () => searchRunRef.current.owns(generation);
    for (const es of streamControllersRef.current) es.close();
    streamControllersRef.current = [];
    setIsLoading(false);
    setError(null);
    try {
      const selection = {
        indexer_result_id: resultId,
        media_type: mediaType,
        media_id: media.id!,
        variant,
        quality_override: null,
        library: null,
      };
      try {
        await downloadTorrentUnified(selection);
      } catch (error) {
        if (!isFlaggedTitleError(error)) throw error;
        if (!current()) return;
        const review = await reviewFlaggedDownload(selection);
        if (!current() || !(await confirmFlaggedTitle()) || !current()) return;
        await downloadTorrentUnified({
          ...selection,
          allow_flagged_title: true,
          review_id: review.review_id,
        });
      }
      toast.success("Torrent download started successfully!");
      onOpenChange(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const msg = apiErrorDetail(
          err,
          "A file already exists at that quality + variant. Pick a different variant tag to keep both, or delete the existing file first.",
        );
        setError(msg);
        toast.info(msg);
      } else {
        const msg = `Failed to download torrent: ${err instanceof ApiError ? err.message : "network error"}`;
        setError(msg);
        toast.error(msg);
      }
    }
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["torrents"] }),
      queryClient.invalidateQueries({ queryKey: [isShow ? "show" : "movie", media.id] }),
    ]);
  }

  const dialogTitle = isShow
    ? isMultiSeason
      ? "Download Selected Seasons"
      : isMultiEpisode
        ? "Download Selected Episodes"
        : isSingleEpisode
          ? `Download Episode ${episodeLabel}`
          : "Download a Season"
    : "Download a Movie";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-[95vw] max-w-6xl sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>{dialogTitle}</DialogTitle>
          <DialogDescription>
            {isSingleEpisode
              ? "Search and download a torrent for this episode. Season packs containing it are also matched."
              : isShow
                ? "Search and download torrents for a specific season or season packs."
                : "Search and download torrents for this movie."}
          </DialogDescription>
          {explanationTarget ? (
            <AcquisitionExplanation
              onFindReplacement={() => void search()}
              onRecovered={refreshAcquisition}
              target={explanationTarget}
            />
          ) : null}
        </DialogHeader>

        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-4 rounded-lg border bg-muted/20 p-4">
            {/* Scope */}
            <div className="flex flex-col gap-1.5">
              <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                Searching for
              </span>
              {isMultiSeason && selectedSeasons ? (
                <p className="text-sm">
                  Seasons{" "}
                  <strong>
                    {selectedSeasons
                      .toSorted((a, b) => a - b)
                      .map((n) => `S${String(n).padStart(2, "0")}`)
                      .join(", ")}
                  </strong>
                </p>
              ) : isMultiEpisode && selectedEpisodes ? (
                <p className="text-sm">
                  Episodes{" "}
                  <strong>
                    {selectedEpisodes
                      .map(
                        (e) =>
                          `S${String(e.seasonNumber).padStart(2, "0")}E${String(e.episodeNumber).padStart(2, "0")}`,
                      )
                      .join(", ")}
                  </strong>
                </p>
              ) : isSingleEpisode ? (
                <p className="text-sm">
                  Episode <strong>{episodeLabel}</strong>
                </p>
              ) : isShow ? (
                <div className="flex items-center gap-2">
                  <Label htmlFor="season-number" className="text-sm">
                    Season
                  </Label>
                  <Input
                    type="number"
                    id="season-number"
                    className="w-20"
                    value={seasonNumber}
                    disabled={advancedMode}
                    onChange={(e) => setSeasonNumber(Number(e.target.value) || 1)}
                  />
                </div>
              ) : (
                <p className="text-sm">
                  <strong>{media.name}</strong>
                </p>
              )}
            </div>

            {/* Filters */}
            {optionsQuery.isError ? (
              <p className="text-sm text-muted-foreground">
                Failed to load quality and codec options
              </p>
            ) : (
              (qualityOptionNames.length > 0 || codecOptionNames.length > 0) && (
                <div className="grid gap-4 sm:grid-cols-2">
                  <FilterChips
                    label="Quality"
                    options={qualityOptionNames}
                    selected={searchQualities}
                    onToggle={(v) => setSearchQualities((s) => toggleIn(s, v))}
                  />
                  <FilterChips
                    label="Codec"
                    options={codecOptionNames}
                    selected={searchCodecs}
                    onToggle={(v) => setSearchCodecs((s) => toggleIn(s, v))}
                  />
                </div>
              )
            )}

            <ReleaseFilters
              value={localFilters}
              onChange={setLocalFilters}
              fileNames={optionsQuery.data?.fileNames ?? false}
            />

            {/* Custom query */}
            {!isMultiSeason && !isMultiEpisode && (
              <div className="flex flex-col gap-2">
                <label className="flex w-fit items-center gap-2 text-sm">
                  <Checkbox
                    checked={useCustomQuery}
                    onCheckedChange={(v) => setUseCustomQuery(v === true)}
                  />
                  Custom search query
                </label>
                {useCustomQuery && (
                  <Input
                    maxLength={500}
                    value={queryOverride}
                    onChange={(e) => setQueryOverride(e.target.value)}
                    placeholder="e.g. Show Name S01 2160p REMUX"
                    className="max-w-md"
                  />
                )}
              </div>
            )}

            <div className="grid max-w-md items-center gap-1.5">
              <Label htmlFor="download-variant">
                Variant <span className="text-muted-foreground">(optional)</span>
              </Label>
              <Input
                id="download-variant"
                value={variant}
                disabled={downloading}
                onChange={(e) => setVariant(e.target.value)}
                placeholder="e.g. remux, director-cut"
              />
              <p className="text-xs text-muted-foreground">
                Needed only to keep a second copy at the same quality as a file you already have.
              </p>
            </div>

            {/* Actions */}
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={search} disabled={isLoading || downloading}>
                {isLoading ? (
                  <LoaderCircle className="mr-2 h-4 w-4 animate-spin" />
                ) : (
                  <SearchIcon className="mr-2 h-4 w-4" />
                )}
                {isLoading ? "Searching…" : "Search"}
              </Button>
              {(searchQualities.length > 0 ||
                searchCodecs.length > 0 ||
                Object.values(localFilters).some(Boolean)) && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setSearchQualities([]);
                    setSearchCodecs([]);
                    setLocalFilters(emptyFilters);
                  }}
                >
                  Clear filters
                </Button>
              )}
              {results && (
                <span className="text-xs text-muted-foreground">
                  {results.length} result{results.length !== 1 ? "s" : ""}
                </span>
              )}
            </div>
          </div>
        </div>

        {error && <div className="my-2 w-full text-center text-sm text-destructive">{error}</div>}

        {!usenet && results?.some((t) => t.usenet) && (
          <p className="text-sm text-muted-foreground">
            Usenet releases (Seed: N/A) need SABnzbd. Turn it on in Settings → Torrents.
          </p>
        )}

        {results && (
          <div className="max-h-[55vh] overflow-y-auto">
            <Table className="w-full table-fixed">
              <TableHeader>
                <TableRow>
                  <TableHead className="sticky left-0 z-10 w-[330px] bg-popover pr-6 max-sm:w-[220px]">
                    Title
                  </TableHead>
                  <TableHead className="w-[70px]">Quality</TableHead>
                  <TableHead className="w-[70px]">Size</TableHead>
                  <TableHead
                    className={
                      results.some((hit) => seedLabel(hit) === "Estimated")
                        ? "w-[92px]"
                        : "w-[60px]"
                    }
                  >
                    Seed
                  </TableHead>
                  <TableHead className="w-[60px]">Score</TableHead>
                  <TableHead className="w-[100px]">Indexer</TableHead>
                  {isShow && <TableHead className="w-[40px]">Season</TableHead>}
                  <TableHead className="w-[110px] text-right">Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {results.map((t) => (
                  <TableRow key={t.group_id ?? t.id}>
                    <TableCell className="sticky left-0 z-10 bg-popover pr-6 font-medium break-words whitespace-normal">
                      {t.title}
                      {"seen_seconds" in t && (
                        <p className="mt-1 text-xs font-normal text-muted-foreground">
                          Previously seen · {seenAge(t.seen_seconds)} · {t.source_count}{" "}
                          {t.source_count === 1 ? "source" : "sources"}
                        </p>
                      )}
                    </TableCell>
                    <TableCell>
                      <MetaPill className="font-mono">
                        {getTorrentQualityString(t.quality)}
                      </MetaPill>
                    </TableCell>
                    <TableCell>{(t.size / 1024 / 1024 / 1024).toFixed(2)}GB</TableCell>
                    <TableCell>{seedLabel(t)}</TableCell>
                    <TableCell>
                      {t.id && media.id ? (
                        <AcquisitionExplanation
                          key={t.id}
                          onFindReplacement={() => void search()}
                          onRecovered={refreshAcquisition}
                          label={String(t.score)}
                          ariaLabel={`Explain the score ${t.score} of ${t.title}`}
                          target={{
                            context: mediaType,
                            media_id: media.id,
                            season_number: isShow
                              ? (resultsSeason ?? t.season?.[0] ?? seasonNumber)
                              : null,
                            episode_number: resultsTarget?.episode_number,
                            query: resultsTarget?.query,
                            indexer_result_id: t.id,
                          }}
                        />
                      ) : (
                        t.score
                      )}
                    </TableCell>
                    <TableCell className="break-words whitespace-normal">
                      {t.indexer ?? "unknown"}
                    </TableCell>
                    {isShow && (
                      <TableCell>
                        {t.season && t.season.length > 0 ? (
                          <MetaPill className="font-mono">
                            S{t.season.map((s) => String(s).padStart(2, "0")).join(", ")}
                          </MetaPill>
                        ) : null}
                      </TableCell>
                    )}
                    <TableCell className="text-right">
                      {"seen_seconds" in t ? (
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={isLoading || downloading}
                          onClick={search}
                        >
                          Refresh
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          className="coarse:min-h-11"
                          disabled={downloading || !t.id || (t.usenet && !usenet)}
                          title={t.usenet && !usenet ? "Needs SABnzbd" : undefined}
                          onPointerDown={() => {
                            pressed.current = t;
                          }}
                          onPointerCancel={() => {
                            pressed.current = null;
                          }}
                          onClick={(event) => startDownload(t, event.detail > 0)}
                        >
                          Download
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
                {results.length === 0 && (
                  <TableRow>
                    <TableCell
                      colSpan={isShow ? 8 : 7}
                      className="text-center text-muted-foreground"
                    >
                      {isLoading ? "Searching…" : "No torrents found."}
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        )}

        {!results && !isLoading && (
          <p className="rounded-lg border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">
            Set any filters above, then run a search.
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function SearchTorrentButton({
  show,
  movie,
  seasonNumber,
  episodeNumber,
  label = "Search",
  size = "sm",
  iconOnly = false,
}: {
  show?: PublicShow;
  movie?: PublicMovie;
  seasonNumber?: number;
  episodeNumber?: number;
  label?: string;
  size?: "sm" | "default" | "icon" | "lg";
  iconOnly?: boolean;
}) {
  const [open, setOpen] = React.useState(false);
  const mediaType: "show" | "movie" = show ? "show" : "movie";
  const media = (show ?? movie)!;
  return (
    <>
      <Button
        variant="ghost"
        size={iconOnly ? "icon" : size}
        className={iconOnly ? "h-7 w-7 text-muted-foreground" : "h-7"}
        title={iconOnly ? label : undefined}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
      >
        {iconOnly ? <SearchIcon className="h-3.5 w-3.5" /> : label}
      </Button>
      {open && (
        <DownloadMediaDialog
          open={open}
          onOpenChange={setOpen}
          mediaType={mediaType}
          media={media}
          seasonNumber={seasonNumber}
          episodeNumber={episodeNumber}
        />
      )}
    </>
  );
}
