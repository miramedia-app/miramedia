// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { MetaDataProviderSearchResult } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

import { MediaSearchInput } from "@/components/media-search-input";

type SearchResult = MetaDataProviderSearchResult;

let qc: QueryClient;
let pending: Map<string, (result: ApiReply) => void>;

function rows(term: string): SearchResult[] {
  return [1, 2, 3].map((i) => ({
    external_id: `${term}-${i}`,
    name: `${term} ${i}`,
    year: null,
    overview: null,
    poster_path: null,
    metadata_provider: "tmdb",
    added: false,
    id: null,
    imdb_id: null,
    vote_average: null,
    original_language: null,
    genres: null,
    cast: null,
  }));
}

/** Answer immediately unless the term is held for a manual resolve. */
function installApi(held: string[] = []) {
  stubApiFetch({
    "GET /api/v1/movies/search": ({ query }) => {
      const term = query.get("query") ?? "";
      if (!held.includes(term)) return { body: rows(term) };
      return new Promise<ApiReply>((resolve) => pending.set(term, resolve));
    },
  });
}

function Harness() {
  const [value, setValue] = React.useState("");
  const [submitted, setSubmitted] = React.useState("");
  return (
    <QueryClientProvider client={qc}>
      <MediaSearchInput
        value={value}
        onValueChange={setValue}
        mediaType="movie"
        onSelect={(r) => setSubmitted(r.name)}
        onSubmit={setSubmitted}
      />
      <output aria-label="Submitted">{submitted}</output>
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

function input() {
  return screen.getByRole("textbox") as HTMLInputElement;
}

function type(text: string) {
  fireEvent.change(input(), { target: { value: text } });
}

function clear() {
  fireEvent.click(screen.getByRole("button", { name: "Clear" }));
}

function suggestionNames(term: string) {
  return screen
    .queryAllByRole("button", { name: new RegExp(`^${term} \\d$`) })
    .map((b) => b.textContent);
}

describe("MediaSearchInput Clear", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    pending = new Map();
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("drops a pending debounce so old suggestions never reopen", async () => {
    installApi();
    render(<Harness />);

    type("dune");
    await advance(100);
    clear();
    await advance(1000);

    expect(input().value).toBe("");
    expect(suggestionNames("dune")).toEqual([]);

    type("matrix");
    await advance(300);

    expect(suggestionNames("matrix")).toEqual(["matrix 1", "matrix 2", "matrix 3"]);
  });

  it("ignores a request that settles after Clear", async () => {
    installApi(["dune"]);
    render(<Harness />);

    type("dune");
    await advance(300);
    expect(pending.has("dune")).toBe(true);

    clear();
    await act(async () => {
      pending.get("dune")!({ body: rows("dune") });
    });
    await advance(1000);

    expect(input().value).toBe("");
    expect(suggestionNames("dune")).toEqual([]);

    type("matrix");
    await advance(300);

    expect(suggestionNames("matrix")).toEqual(["matrix 1", "matrix 2", "matrix 3"]);
  });

  it("submits the new term instead of a row selected before Clear", async () => {
    installApi(["matrix"]);
    render(<Harness />);

    type("dune");
    await advance(300);
    expect(suggestionNames("dune")).toHaveLength(3);
    fireEvent.keyDown(input(), { key: "ArrowDown" });

    clear();
    type("matrix");
    await advance(300);
    expect(pending.has("matrix")).toBe(true);

    fireEvent.keyDown(input(), { key: "Enter" });

    expect(screen.getByRole("status", { name: "Submitted" }).textContent).toBe("matrix");
    expect(input().value).toBe("matrix");
  });
});
