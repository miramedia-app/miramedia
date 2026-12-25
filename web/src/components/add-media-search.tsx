"use client";

import * as React from "react";
import { LoaderCircle, TriangleAlert } from "lucide-react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { AddMediaCard } from "@/components/add-media-card";
import { MEDIA_ADD_COLUMNS_CLASS, MediaGridSkeleton } from "@/components/media-grid-skeleton";
import { MediaSearchInput } from "@/components/media-search-input";
import { Button } from "@/components/ui/button";
import { getPopularMovies, searchForMovie } from "@/lib/api/gen/endpoints/movies/movies";
import {
  getRecommendedShows,
  searchMetadataProvidersForAShow,
} from "@/lib/api/gen/endpoints/shows/shows";
import type { MetaDataProviderSearchResult } from "@/lib/api/gen/models";

/** The smallest full page of a provider. A shorter page is the last one. */
const MIN_PAGE_SIZE = 10;

type MediaType = "show" | "movie";

/** The provider can repeat a title on the next page. */
function uniqueResults(pages: MetaDataProviderSearchResult[][]): MetaDataProviderSearchResult[] {
  const byId = new Map<string, MetaDataProviderSearchResult>();
  for (const result of pages.flat()) {
    const id = String(result.external_id);
    if (!byId.has(id)) byId.set(id, result);
  }
  return [...byId.values()];
}

/** Trending titles, or the result of a search, with View, Add, or Request on each title. */
export function AddMediaSearch({
  mediaType,
  query,
  onQueryChange,
}: {
  mediaType: MediaType;
  /** The submitted search. An empty text shows the trending titles. */
  query: string;
  onQueryChange: (query: string) => void;
}) {
  const [searchTerm, setSearchTerm] = React.useState(query);
  React.useEffect(() => setSearchTerm(query), [query]);

  const isShow = mediaType === "show";
  const browsing = query.length === 0;

  // The `added` and `id` values show the library of now, so a page that opens
  // again gets them again.
  const browse = useInfiniteQuery({
    queryKey: ["media-browse", mediaType],
    queryFn: ({ pageParam: skip, signal }) =>
      isShow ? getRecommendedShows({ skip }, { signal }) : getPopularMovies({ skip }, { signal }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) =>
      lastPage.length < MIN_PAGE_SIZE ||
      uniqueResults(pages).length === uniqueResults(pages.slice(0, -1)).length
        ? undefined
        : pages.reduce((sum, page) => sum + page.length, 0),
    enabled: browsing,
    staleTime: 60 * 1000,
    refetchOnMount: "always",
  });
  const search = useQuery({
    queryKey: ["media-search", mediaType, query],
    queryFn: ({ signal }) =>
      isShow
        ? searchMetadataProvidersForAShow({ query }, { signal })
        : searchForMovie({ query }, { signal }),
    enabled: !browsing,
    staleTime: 60 * 1000,
    refetchOnMount: "always",
  });

  const active = browsing ? browse : search;
  const results = React.useMemo(
    () => (browsing ? uniqueResults(browse.data?.pages ?? []) : search.data),
    [browsing, browse.data, search.data],
  );

  const endRef = React.useRef<HTMLDivElement>(null);
  const { fetchNextPage, isFetching: browseFetching, isFetchNextPageError } = browse;
  const canLoadMore = browsing && browse.hasNextPage && !browseFetching && !isFetchNextPageError;
  React.useEffect(() => {
    if (!canLoadMore || !endRef.current) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry?.isIntersecting) void fetchNextPage();
      },
      { rootMargin: "400px" },
    );
    observer.observe(endRef.current);
    return () => observer.disconnect();
  }, [canLoadMore, fetchNextPage]);

  return (
    <>
      <MediaSearchInput
        value={searchTerm}
        onValueChange={(value) => {
          setSearchTerm(value);
          if (!value) onQueryChange("");
        }}
        mediaType={mediaType}
        placeholder={`Search for a ${mediaType}…`}
        onSelect={(result) => onQueryChange(result.name)}
        onSubmit={(value) => onQueryChange(value.trim())}
        onSubmitClick={() => onQueryChange(searchTerm.trim())}
        submitLoading={active.isFetching}
      />

      {active.isPending ? (
        <MediaGridSkeleton columnsClass={MEDIA_ADD_COLUMNS_CLASS} />
      ) : !results?.length && active.isError ? (
        <div className="flex min-h-80 flex-col items-center justify-center gap-3 rounded-lg border border-dashed p-6 text-center">
          <TriangleAlert className="h-8 w-8 text-muted-foreground" />
          <p className="max-w-xs text-sm text-muted-foreground">
            Unable to reach the metadata provider. Check your configuration and try again.
          </p>
          <Button variant="outline" onClick={() => void active.refetch()}>
            Retry
          </Button>
        </div>
      ) : !results?.length ? (
        <p className="mx-auto py-8 text-muted-foreground">
          {browsing
            ? "Nothing is trending right now."
            : `No ${isShow ? "shows" : "movies"} found for "${query}".`}
        </p>
      ) : (
        <div className={`grid w-full gap-3 md:gap-4 ${MEDIA_ADD_COLUMNS_CLASS}`}>
          {results.map((result) => (
            <AddMediaCard key={String(result.external_id)} result={result} isShow={isShow} />
          ))}
        </div>
      )}

      {browsing && browse.isFetchingNextPage && (
        <div className="flex w-full justify-center py-8">
          <LoaderCircle className="h-6 w-6 animate-spin text-muted-foreground" />
        </div>
      )}
      {browsing && isFetchNextPageError && !browse.isFetchingNextPage && (
        <div className="flex w-full items-center justify-center gap-3 py-8 text-sm text-muted-foreground">
          The next titles did not load.
          <Button variant="outline" size="sm" onClick={() => void fetchNextPage()}>
            Retry
          </Button>
        </div>
      )}
      <div ref={endRef} />
    </>
  );
}
