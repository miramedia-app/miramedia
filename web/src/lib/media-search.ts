import { searchForMovie } from "@/lib/api/gen/endpoints/movies/movies";
import { searchMetadataProvidersForAShow } from "@/lib/api/gen/endpoints/shows/shows";
import type { MetaDataProviderSearchResult } from "@/lib/api/gen/models";

export type MediaSearchResult = MetaDataProviderSearchResult;

export type MediaSearchType = "show" | "movie";

/** Suggestion rows the search dropdown will render at most. */
export const MEDIA_SEARCH_LIMIT = 8;

/**
 * Fetch search suggestions for the dropdown.
 *
 * A metadata-provider outage must not resolve to `[]` and render as an
 * innocent "no results". Failures are rethrown as "Search unavailable" so React
 * Query surfaces them and the dropdown can say so. Aborts are rethrown as-is.
 */
export async function fetchMediaSuggestions(
  mediaType: MediaSearchType,
  query: string,
  signal?: AbortSignal,
): Promise<MediaSearchResult[]> {
  let data: MediaSearchResult[];
  try {
    data =
      mediaType === "show"
        ? await searchMetadataProvidersForAShow({ query }, { signal })
        : await searchForMovie({ query }, { signal });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") throw err;
    throw new Error("Search unavailable");
  }
  return (data ?? []).slice(0, MEDIA_SEARCH_LIMIT);
}
