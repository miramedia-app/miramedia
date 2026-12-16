"use client";

import { useQuery } from "@tanstack/react-query";
import { getShowLibraries } from "@/lib/api/gen/endpoints/shows/shows";
import { getMovieLibraries } from "@/lib/api/gen/endpoints/movies/movies";
import type { LibraryItem as LibraryItemModel } from "@/lib/api/gen/models";

export type LibraryItem = LibraryItemModel;
export type MediaKind = "show" | "movie";

export function useLibraries(mediaType: MediaKind) {
  return useQuery({
    queryKey: ["libraries", mediaType],
    queryFn: ({ signal }) =>
      mediaType === "show" ? getShowLibraries({ signal }) : getMovieLibraries({ signal }),
    staleTime: 5 * 60 * 1000,
  });
}
