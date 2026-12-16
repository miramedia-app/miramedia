"use client";

import * as React from "react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
  ComboboxTrigger,
} from "@/components/ui/combobox";
import { setShowLibrary } from "@/lib/api/gen/endpoints/shows/shows";
import { setMovieLibrary } from "@/lib/api/gen/endpoints/movies/movies";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { useLibraries, type LibraryItem } from "@/hooks/use-libraries";
import type { PublicMovie, PublicShow } from "@/lib/api/gen/models";

type Media = PublicShow | PublicMovie;
type MediaType = "show" | "movie";

function confirmedLibrary(library: string | null | undefined): string {
  return !library || library === "" ? "Default" : library;
}

type LibraryJob = {
  titleId: string;
  mediaType: MediaType;
  libraryName: string;
  generation: number;
  done: () => void;
};

async function postLibrary(job: LibraryJob) {
  if (job.mediaType === "show") await setShowLibrary(job.titleId, { library: job.libraryName });
  else await setMovieLibrary(job.titleId, { library: job.libraryName });
}

export function LibraryCombobox({ media, mediaType }: { media: Media; mediaType: MediaType }) {
  const queryClient = useQueryClient();
  const titleId = media.id ?? "";
  const confirmed = confirmedLibrary(media.library);
  const titleRef = React.useRef(titleId);
  titleRef.current = titleId;
  const generation = React.useRef(0);
  const queue = React.useRef<{ running: boolean; pending: LibraryJob[] }>({
    running: false,
    pending: [],
  });
  const queryClientRef = React.useRef(queryClient);
  queryClientRef.current = queryClient;

  const [trackedTitle, setTrackedTitle] = React.useState(titleId);
  const [pending, setPending] = React.useState<string | null>(null);
  const [accepted, setAccepted] = React.useState<string | null>(null);
  const titleChanged = titleId !== trackedTitle;
  if (titleChanged) {
    setTrackedTitle(titleId);
    setPending(null);
    setAccepted(null);
  }
  const activePending = titleChanged ? null : pending;
  const activeAccepted = titleChanged ? null : accepted;
  if (!titleChanged && activeAccepted !== null && activeAccepted === confirmed) {
    setAccepted(null);
  }
  const shown =
    activePending ??
    (activeAccepted !== null && activeAccepted !== confirmed ? activeAccepted : null) ??
    confirmed;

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
            await postLibrary(job);
          } catch (error) {
            failed = error ?? new Error("Save failed");
          }
          const superseded = queue.current.pending.some((item) => item.generation > job.generation);
          const visible = job.generation === generation.current && titleRef.current === job.titleId;
          try {
            if (!failed) {
              await queryClientRef.current.invalidateQueries({
                queryKey: [job.mediaType === "show" ? "show" : "movie", job.titleId],
              });
            }
            if (!superseded && visible) {
              if (failed) {
                setPending(null);
                toast.error(apiErrorDetail(failed, "Failed to update library"));
              } else {
                setPending(null);
                setAccepted(job.libraryName);
                toast.success(`Library updated to ${job.libraryName}`);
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

  const mediaTypeRef = React.useRef(mediaType);
  mediaTypeRef.current = mediaType;

  function handleSelect(libraryName: string) {
    const currentTitle = titleRef.current;
    const gen = ++generation.current;
    setPending(libraryName);
    void new Promise<void>((resolve) => {
      const job: LibraryJob = {
        titleId: currentTitle,
        mediaType: mediaTypeRef.current,
        libraryName,
        generation: gen,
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
  }

  const librariesQuery = useLibraries(mediaType);
  const loadError = librariesQuery.isError ? "Failed to load libraries" : null;
  const libraries = React.useMemo(() => {
    const list = librariesQuery.data ?? [];
    const others = list.filter((l) => l.name !== "Default");
    const defaultItem =
      list.find((l) => l.name === "Default") ??
      ({ name: "Default", path: "Default" } as LibraryItem);
    return [defaultItem, ...others];
  }, [librariesQuery.data]);

  const libraryNames = React.useMemo(() => libraries.map((item) => item.name), [libraries]);

  return (
    <Combobox
      items={libraryNames}
      value={shown}
      onValueChange={(next) => {
        if (next) handleSelect(next);
      }}
      autoHighlight
    >
      <ComboboxTrigger
        render={<Button variant="outline" className="flex-1 justify-between font-normal" />}
      >
        <span className="truncate">{shown || "Select Library"}</span>
      </ComboboxTrigger>
      <ComboboxContent className="w-[200px]" aria-label="Library">
        <ComboboxInput showTrigger={false} placeholder="Search library..." />
        {loadError ? (
          <p className="p-2 text-sm text-muted-foreground">{loadError}</p>
        ) : (
          <>
            <ComboboxEmpty>No library found.</ComboboxEmpty>
            <ComboboxList>
              {(name: string) => (
                <ComboboxItem key={name} value={name}>
                  {name}
                </ComboboxItem>
              )}
            </ComboboxList>
          </>
        )}
      </ComboboxContent>
    </Combobox>
  );
}
