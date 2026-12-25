// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { MetaDataProviderSearchResult } from "@/lib/api/gen/models";
import { stubApiFetch } from "@/test-utils/api-fetch";

vi.mock("@/components/add-media-card", () => ({
  AddMediaCard: ({ result }: { result: { external_id: string; added: boolean } }) => (
    <p data-testid="card">
      {result.external_id}:{result.added ? "added" : "new"}
    </p>
  ),
}));

import { AddMediaSearch } from "@/components/add-media-search";

type SearchResult = MetaDataProviderSearchResult;
type MediaType = "show" | "movie";

const PROVIDER_ROWS = 13;
const SUGGESTION_ROWS = 8;

/** The end of the list comes into view when a test calls `reachEnd`. */
const observers: FakeObserver[] = [];
class FakeObserver {
  constructor(private readonly notify: (entries: { isIntersecting: boolean }[]) => void) {}
  observe() {
    observers.push(this);
  }
  disconnect() {
    observers.splice(observers.indexOf(this), 1);
  }
  fire() {
    this.notify([{ isIntersecting: true }]);
  }
}

async function reachEnd() {
  for (const observer of [...observers]) observer.fire();
  await advance(0);
}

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

function Harness({ mediaType }: { mediaType: MediaType }) {
  const [query, setQuery] = React.useState("");
  return (
    <QueryClientProvider client={qc}>
      <AddMediaSearch mediaType={mediaType} query={query} onQueryChange={setQuery} />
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
  return screen.queryAllByTestId("card").map((card) => card.textContent);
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
    observers.length = 0;
    vi.stubGlobal("IntersectionObserver", FakeObserver);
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

  it("loads the next titles at the end of the list and stops at the last page", async () => {
    const skips: string[] = [];
    stubApiFetch({
      [`GET /api/v1/${mediaType}s/recommended`]: ({ query }) => {
        const skip = Number(query.get("skip"));
        skips.push(String(skip));
        // The second page repeats the last title of the first one.
        const first = skip === 0 ? 0 : skip - 1;
        return { body: skip > 40 ? [] : Array.from({ length: 20 }, (_, i) => row(first + i)) };
      },
    });
    render(<Harness mediaType={mediaType} />);
    await advance(0);
    expect(resultRows()).toHaveLength(20);

    await reachEnd();
    expect(resultRows()).toHaveLength(39);
    await reachEnd();
    await reachEnd();
    await reachEnd();

    expect(skips).toEqual(["0", "20", "40", "60"]);
    expect(new Set(resultRows()).size).toBe(resultRows().length);
  });

  it("goes back to the trending titles when the search is cleared", async () => {
    render(<Harness mediaType={mediaType} />);
    await advance(0);
    type("dune");
    submit();
    await advance(0);
    expectAllResults("new");

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await advance(0);

    expect(resultRows()).toEqual([]);
    expect(screen.getByText("Nothing is trending right now.")).toBeTruthy();
  });

  it("asks the provider again after an error", async () => {
    let fails = true;
    stubApiFetch({
      [`GET /api/v1/${mediaType}s/recommended`]: () =>
        fails ? { status: 503, body: { detail: "down" } } : { body: [row(1)] },
    });
    render(<Harness mediaType={mediaType} />);
    await advance(0);
    fails = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await advance(0);
    expect(resultRows()).toEqual(["ext-1:new"]);
  });
});
