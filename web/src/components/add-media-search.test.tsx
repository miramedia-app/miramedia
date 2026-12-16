// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { MetaDataProviderSearchResult } from "@/lib/api/gen/models";
import { stubApiFetch } from "@/test-utils/api-fetch";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), info: vi.fn(), error: vi.fn() } }));

import { AddMediaSearch } from "@/components/add-media-search";

type SearchResult = MetaDataProviderSearchResult;
type MediaType = "show" | "movie";

const PROVIDER_ROWS = 13;
const SUGGESTION_ROWS = 8;

let qc: QueryClient;
let added: boolean;

function row(i: number): SearchResult {
  return {
    external_id: `ext-${i}`,
    name: `Dune ${i}`,
    year: null,
    overview: null,
    poster_path: null,
    metadata_provider: "tmdb",
    added,
    id: added ? `lib-${i}` : null,
    imdb_id: null,
    vote_average: null,
    original_language: null,
    genres: null,
    cast: null,
  };
}

function installApi(mediaType: MediaType) {
  stubApiFetch({
    [`GET /api/v1/${mediaType}s/recommended`]: () => ({ body: [] }),
    [`GET /api/v1/${mediaType}s/search`]: () => ({
      body: Array.from({ length: PROVIDER_ROWS }, (_, i) => row(i)),
    }),
  });
}

/** Stateful parent that renders the rows AddMediaSearch reports upward. */
function Harness({ mediaType }: { mediaType: MediaType }) {
  const [results, setResults] = React.useState<SearchResult[] | null>(null);
  const [isLoading, setIsLoading] = React.useState(false);
  const [hasMore, setHasMore] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  return (
    <QueryClientProvider client={qc}>
      <AddMediaSearch
        mediaType={mediaType}
        results={results}
        onResultsChange={setResults}
        isLoading={isLoading}
        onLoadingChange={setIsLoading}
        hasMore={hasMore}
        onHasMoreChange={setHasMore}
        errorMessage={errorMessage}
        onErrorMessageChange={setErrorMessage}
      />
      <ul aria-label="Results">
        {(results ?? []).map((r) => (
          <li key={r.external_id}>
            {r.external_id}:{r.added ? "added" : "new"}
          </li>
        ))}
      </ul>
    </QueryClientProvider>
  );
}

/** Advance fake time, then flush the renders, fetches and notifies it triggers. */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  for (let i = 0; i < 3; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
  }
}

function resultRows() {
  return within(screen.getByRole("list", { name: "Results" }))
    .queryAllByRole("listitem")
    .map((li) => li.textContent);
}

function suggestionRows() {
  return screen.queryAllByRole("button", { name: /^Dune \d+/ });
}

function type(text: string) {
  fireEvent.change(screen.getByRole("textbox"), { target: { value: text } });
}

function submit() {
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
}

function expectAllResults(state: "added" | "new") {
  expect(resultRows()).toEqual(
    Array.from({ length: PROVIDER_ROWS }, (_, i) => `ext-${i}:${state}`),
  );
}

describe.each<MediaType>(["movie", "show"])("AddMediaSearch (%s)", (mediaType) => {
  beforeEach(() => {
    vi.useFakeTimers();
    qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    added = false;
    installApi(mediaType);
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("returns every row when submitted after suggestions were cached", async () => {
    render(<Harness mediaType={mediaType} />);
    await advance(0);

    type("dune");
    await advance(300);
    expect(suggestionRows()).toHaveLength(SUGGESTION_ROWS);

    submit();
    await advance(0);

    expectAllResults("new");
  });

  it("keeps suggestions capped when the full search filled first", async () => {
    render(<Harness mediaType={mediaType} />);
    await advance(0);

    type("dune");
    submit();
    await advance(0);
    expectAllResults("new");

    await advance(300);

    expect(suggestionRows()).toHaveLength(SUGGESTION_ROWS);
    expectAllResults("new");
  });

  it("refreshes both caches through the shared media-search prefix", async () => {
    render(<Harness mediaType={mediaType} />);
    await advance(0);

    type("dune");
    await advance(300);
    submit();
    await advance(0);
    expectAllResults("new");
    expect(suggestionRows()).toHaveLength(SUGGESTION_ROWS);

    added = true;
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ["media-search", mediaType] });
    });
    await advance(0);

    expectAllResults("added");
    const suggestions = suggestionRows();
    expect(suggestions).toHaveLength(SUGGESTION_ROWS);
    for (const suggestion of suggestions) expect(suggestion.textContent).toContain("Added");
  });
});
