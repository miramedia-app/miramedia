"use client";

import * as React from "react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import type { PreferenceMode } from "@/components/preference-multi-select";
import {
  setMovieContinuousDownload,
  setMoviePruneExempt,
  setMovieSkipped,
  setMoviePreferredCodec,
  setMoviePreferredQuality,
  setMovieSubtitleLanguages,
  updateMovieMetadata,
} from "@/lib/api/gen/endpoints/movies/movies";
import {
  setShowContinuousDownload,
  setShowPreferredCodec,
  setShowPreferredQuality,
  setShowPruneExempt,
  setShowSkipped,
  setShowSubtitleLanguages,
  updateShowsMetadata,
} from "@/lib/api/gen/endpoints/shows/shows";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { qk } from "@/lib/query-keys";
import { useQualityCodecOptions } from "@/hooks/use-quality-codec-options";

export type MediaKind = "show" | "movie";

type MediaInput = {
  id?: string | null;
  preferred_quality?: string[] | null;
  preferred_codec?: string[] | null;
  subtitle_languages?: string[] | null;
  continuous_download?: boolean | null;
  skipped?: boolean | null;
  prune_exempt?: boolean;
};

function toMode(value: string[] | null | undefined): PreferenceMode {
  if (value == null) return "default";
  if (value.length === 0) return "any";
  return "specific";
}

function bodyFor(mode: PreferenceMode, selected: string[]): string[] | null {
  if (mode === "default") return null;
  if (mode === "any") return [];
  return selected;
}

function listsEqual(a: string[], b: string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

type ModeChoice = { mode: PreferenceMode; selected: string[] };

function modeChoiceSame(a: ModeChoice, b: ModeChoice): boolean {
  return a.mode === b.mode && listsEqual(a.selected, b.selected);
}

function confirmedModeChoice(value: string[] | null | undefined): ModeChoice {
  return {
    mode: toMode(value),
    selected: Array.isArray(value) ? [...value] : [],
  };
}

// [] means Any. An empty Specific selection stays local so the picker can open.
function isEmptySpecific(choice: ModeChoice): boolean {
  return choice.mode === "specific" && choice.selected.length === 0;
}

function neverDraft(_value: string[]): boolean {
  return false;
}

type SaveJob<T> = {
  titleId: string;
  value: T;
  generation: number;
  run: () => Promise<void>;
  invalidate: () => Promise<unknown>;
  done: () => void;
};

function useConfirmedField<T>({
  titleId,
  confirmed,
  same,
  isDraft,
  write,
  invalidate,
  errorText,
  successText,
}: {
  titleId: string;
  confirmed: T;
  same: (left: T, right: T) => boolean;
  isDraft: (value: T) => boolean;
  write: (value: T, titleId: string) => Promise<void>;
  invalidate: (titleId: string) => Promise<unknown>;
  errorText: string;
  successText: string;
}): { value: T; commit: (value: T) => Promise<void> } {
  const titleRef = React.useRef(titleId);
  titleRef.current = titleId;
  const generation = React.useRef(0);
  const queue = React.useRef<{ running: boolean; pending: SaveJob<T>[] }>({
    running: false,
    pending: [],
  });
  const writeRef = React.useRef(write);
  writeRef.current = write;
  const invalidateRef = React.useRef(invalidate);
  invalidateRef.current = invalidate;
  const isDraftRef = React.useRef(isDraft);
  isDraftRef.current = isDraft;
  const errorTextRef = React.useRef(errorText);
  errorTextRef.current = errorText;
  const successTextRef = React.useRef(successText);
  successTextRef.current = successText;

  const [trackedTitle, setTrackedTitle] = React.useState(titleId);
  const [draft, setDraft] = React.useState<T | null>(null);
  const [pending, setPending] = React.useState<T | null>(null);
  const [accepted, setAccepted] = React.useState<T | null>(null);

  const titleChanged = titleId !== trackedTitle;
  if (titleChanged) {
    setTrackedTitle(titleId);
    setDraft(null);
    setPending(null);
    setAccepted(null);
  }

  const activeDraft = titleChanged ? null : draft;
  const activePending = titleChanged ? null : pending;
  const activeAccepted = titleChanged ? null : accepted;
  if (!titleChanged && activeAccepted !== null && same(activeAccepted, confirmed)) {
    setAccepted(null);
  }

  let value = confirmed;
  if (activeAccepted !== null && !same(activeAccepted, confirmed)) value = activeAccepted;
  if (activeDraft !== null) value = activeDraft;
  if (activePending !== null) value = activePending;

  const drainRef = React.useRef<() => void>(() => {});
  drainRef.current = () => {
    if (queue.current.running) return;
    queue.current.running = true;
    void (async () => {
      try {
        while (queue.current.pending.length > 0) {
          const job = queue.current.pending.shift();
          if (!job) break;
          let failed: unknown = null;
          try {
            await job.run();
          } catch (error) {
            failed = error ?? new Error("Save failed");
          }
          const superseded = queue.current.pending.some((item) => item.generation > job.generation);
          const visible = job.generation === generation.current && titleRef.current === job.titleId;
          try {
            if (!failed) await job.invalidate();
            if (!superseded && visible) {
              if (failed) {
                setDraft(null);
                setPending(null);
                toast.error(apiErrorDetail(failed, errorTextRef.current));
              } else {
                setDraft(null);
                setPending(null);
                setAccepted(job.value);
                toast.success(successTextRef.current);
              }
            }
          } finally {
            job.done();
          }
        }
      } finally {
        queue.current.running = false;
        if (queue.current.pending.length > 0) drainRef.current();
      }
    })();
  };

  const commit = React.useCallback((next: T) => {
    const currentTitle = titleRef.current;
    const gen = ++generation.current;
    if (isDraftRef.current(next)) {
      queue.current.pending = queue.current.pending.filter((job) => {
        if (job.titleId !== currentTitle) return true;
        job.done();
        return false;
      });
      setDraft(next);
      setPending(null);
      return Promise.resolve();
    }

    setDraft(null);
    setPending(next);
    const run = writeRef.current;
    const invalidateJob = invalidateRef.current;
    return new Promise<void>((resolve) => {
      const job: SaveJob<T> = {
        titleId: currentTitle,
        value: next,
        generation: gen,
        run: () => run(next, currentTitle),
        invalidate: () => invalidateJob(currentTitle),
        done: resolve,
      };
      const pendingJobs = queue.current.pending;
      const tail = pendingJobs[pendingJobs.length - 1];
      if (tail && tail.titleId === currentTitle) {
        tail.done();
        pendingJobs[pendingJobs.length - 1] = job;
      } else {
        pendingJobs.push(job);
      }
      drainRef.current();
    });
  }, []);

  return { value, commit };
}

type MediaApi = {
  quality: (id: string, preferredQuality: string[] | null) => Promise<unknown>;
  codec: (id: string, preferredCodec: string[] | null) => Promise<unknown>;
  subtitleLanguages: (id: string, languages: string[] | null) => Promise<unknown>;
  continuousDownload: (id: string, continuousDownload: boolean | null) => Promise<unknown>;
  skip: (id: string, skipped: boolean) => Promise<unknown>;
  pruneExempt: (id: string, pruneExempt: boolean) => Promise<unknown>;
  metadata: (id: string) => Promise<unknown>;
  invalidateKey: "show" | "movie";
};

// Subtitle languages and continuous download travel as query parameters;
// null means "use the default", which the API expresses by omitting them.
const MEDIA_API: Record<MediaKind, MediaApi> = {
  show: {
    quality: (id, preferred_quality) => setShowPreferredQuality(id, { preferred_quality }),
    codec: (id, preferred_codec) => setShowPreferredCodec(id, { preferred_codec }),
    subtitleLanguages: (id, languages) =>
      setShowSubtitleLanguages(id, languages ? { subtitle_languages: languages } : {}),
    continuousDownload: (id, value) =>
      setShowContinuousDownload(id, value === null ? {} : { continuous_download: value }),
    skip: (id, skipped) => setShowSkipped(id, { skipped }),
    pruneExempt: (id, prune_exempt) => setShowPruneExempt(id, { prune_exempt }),
    metadata: (id) => updateShowsMetadata(id),
    invalidateKey: "show",
  },
  movie: {
    quality: (id, preferred_quality) => setMoviePreferredQuality(id, { preferred_quality }),
    codec: (id, preferred_codec) => setMoviePreferredCodec(id, { preferred_codec }),
    subtitleLanguages: (id, languages) =>
      setMovieSubtitleLanguages(id, languages ? { subtitle_languages: languages } : {}),
    continuousDownload: (id, value) =>
      setMovieContinuousDownload(id, value === null ? {} : { continuous_download: value }),
    skip: (id, skipped) => setMovieSkipped(id, { skipped }),
    pruneExempt: (id, prune_exempt) => setMoviePruneExempt(id, { prune_exempt }),
    metadata: (id) => updateMovieMetadata(id),
    invalidateKey: "movie",
  },
};

export function useMediaPreferences(media: MediaInput, kind: MediaKind) {
  const queryClient = useQueryClient();
  const cfg = MEDIA_API[kind];

  const optionsQuery = useQualityCodecOptions();

  const enabledQualityNames = React.useMemo(
    () =>
      (optionsQuery.data?.qualityOptions ?? []).flatMap((o) =>
        o.enabled !== false ? [o.name] : [],
      ),
    [optionsQuery.data?.qualityOptions],
  );
  const enabledCodecNames = React.useMemo(
    () =>
      (optionsQuery.data?.codecOptions ?? []).flatMap((o) => (o.enabled !== false ? [o.name] : [])),
    [optionsQuery.data?.codecOptions],
  );

  const [refreshing, setRefreshing] = React.useState(false);

  const id = media.id!;

  const invalidate = React.useCallback(
    () => queryClient.invalidateQueries({ queryKey: [cfg.invalidateKey, id] }),
    [queryClient, cfg.invalidateKey, id],
  );

  const invalidateTitle = React.useCallback(
    (titleId: string) => queryClient.invalidateQueries({ queryKey: [cfg.invalidateKey, titleId] }),
    [queryClient, cfg.invalidateKey],
  );

  const writeQuality = React.useCallback(
    async (choice: ModeChoice, titleId: string) => {
      await cfg.quality(titleId, bodyFor(choice.mode, choice.selected));
    },
    [cfg],
  );

  const writeCodec = React.useCallback(
    async (choice: ModeChoice, titleId: string) => {
      await cfg.codec(titleId, bodyFor(choice.mode, choice.selected));
    },
    [cfg],
  );

  const writeSubtitles = React.useCallback(
    async (langs: string[], titleId: string) => {
      await cfg.subtitleLanguages(titleId, langs.length > 0 ? langs : null);
    },
    [cfg],
  );

  const quality = useConfirmedField({
    titleId: id,
    confirmed: confirmedModeChoice(media.preferred_quality),
    same: modeChoiceSame,
    isDraft: isEmptySpecific,
    write: writeQuality,
    invalidate: invalidateTitle,
    errorText: "Failed to update quality preference",
    successText: "Quality preference updated",
  });
  const codec = useConfirmedField({
    titleId: id,
    confirmed: confirmedModeChoice(media.preferred_codec),
    same: modeChoiceSame,
    isDraft: isEmptySpecific,
    write: writeCodec,
    invalidate: invalidateTitle,
    errorText: "Failed to update codec preference",
    successText: "Codec preference updated",
  });
  const subtitles = useConfirmedField({
    titleId: id,
    confirmed: Array.isArray(media.subtitle_languages) ? [...media.subtitle_languages] : [],
    same: listsEqual,
    isDraft: neverDraft,
    write: writeSubtitles,
    invalidate: (titleId) =>
      Promise.all([
        invalidateTitle(titleId),
        queryClient.invalidateQueries({ queryKey: ["subtitles"] }),
      ]),
    errorText: "Failed to update subtitle languages",
    successText: "Subtitle languages updated",
  });

  const saveQuality = React.useCallback(
    (mode: PreferenceMode, selected: string[]) => quality.commit({ mode, selected: [...selected] }),
    [quality],
  );
  const saveCodec = React.useCallback(
    (mode: PreferenceMode, selected: string[]) => codec.commit({ mode, selected: [...selected] }),
    [codec],
  );
  const saveSubtitleLanguages = React.useCallback(
    (langs: string[]) => subtitles.commit([...langs]),
    [subtitles],
  );

  const saveContinuousDownload = React.useCallback(
    async (v: string) => {
      const continuous_download = v === "null" ? null : v === "true";
      try {
        await cfg.continuousDownload(id, continuous_download);
      } catch {
        toast.error("Failed to update continuous download");
        return;
      }
      await invalidate();
    },
    [cfg, id, invalidate],
  );

  const toggleSkipped = React.useCallback(async () => {
    try {
      await cfg.skip(id, !media.skipped);
    } catch {
      toast.error("Failed to update skip status");
      return;
    }
    const label = kind === "movie" ? "Movie" : "Show";
    toast.success(media.skipped ? `${label} marked as wanted` : `${label} marked as skipped`);
    await invalidate();
  }, [cfg, id, media.skipped, kind, invalidate]);

  const [savingPruneExempt, setSavingPruneExempt] = React.useState(false);
  const [pruneExemptError, setPruneExemptError] = React.useState<string | null>(null);
  const setPruneExempt = React.useCallback(
    async (prune_exempt: boolean) => {
      setSavingPruneExempt(true);
      setPruneExemptError(null);
      try {
        await cfg.pruneExempt(id, prune_exempt);
        await invalidate();
        await queryClient.invalidateQueries({
          queryKey: kind === "movie" ? qk.movies.all : qk.shows.all,
        });
        await queryClient.invalidateQueries({ queryKey: qk.prune.all });
        toast.success(prune_exempt ? "Title protected from prune" : "Prune protection removed");
      } catch {
        setPruneExemptError("Failed to update Keep forever. Try again.");
      } finally {
        setSavingPruneExempt(false);
      }
    },
    [kind, cfg, id, invalidate, queryClient],
  );

  const refreshMetadata = React.useCallback(async () => {
    setRefreshing(true);
    try {
      try {
        await cfg.metadata(id);
      } catch {
        toast.error("Failed to refresh metadata");
        return;
      }
      toast.success("Metadata refreshed");
      await invalidate();
      // The cards of the library show the name, year, and rating too.
      await queryClient.invalidateQueries({
        queryKey: kind === "movie" ? qk.movies.all : qk.shows.all,
      });
    } finally {
      setRefreshing(false);
    }
  }, [kind, cfg, id, invalidate, queryClient]);

  const loadError = optionsQuery.isError ? "Failed to load quality and codec options" : null;

  return {
    enabledQualityNames,
    enabledCodecNames,
    loadError,
    qualityMode: quality.value.mode,
    qualitySelected: quality.value.selected,
    codecMode: codec.value.mode,
    codecSelected: codec.value.selected,
    subtitleLanguages: subtitles.value,
    refreshing,
    saveQuality,
    saveCodec,
    saveSubtitleLanguages,
    saveContinuousDownload,
    toggleSkipped,
    setPruneExempt,
    savingPruneExempt,
    pruneExemptError,
    refreshMetadata,
  };
}
