import { afterEach, describe, expect, it, vi } from "vitest";

import { MEDIA_SEARCH_LIMIT, fetchMediaSuggestions } from "@/lib/media-search";
import { stubApiFetch } from "@/test-utils/api-fetch";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("fetchMediaSuggestions", () => {
  it("throws instead of resolving to an empty list when the API errors", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubApiFetch({
      "GET /api/v1/shows/search": () => ({ status: 502, body: { detail: "provider down" } }),
    });

    await expect(fetchMediaSuggestions("show", "dune")).rejects.toThrow("Search unavailable");
  });

  it("throws when the request fails at the transport level", async () => {
    stubApiFetch({
      "GET /api/v1/movies/search": () => {
        throw new TypeError("Failed to fetch");
      },
    });

    await expect(fetchMediaSuggestions("movie", "dune")).rejects.toThrow("Search unavailable");
  });

  it("returns results capped at the dropdown limit", async () => {
    const many = Array.from({ length: MEDIA_SEARCH_LIMIT + 5 }, (_, i) => ({ external_id: i }));
    stubApiFetch({ "GET /api/v1/shows/search": () => ({ body: many }) });

    const results = await fetchMediaSuggestions("show", "dune");

    expect(results).toHaveLength(MEDIA_SEARCH_LIMIT);
  });

  it("tolerates a missing body", async () => {
    stubApiFetch({ "GET /api/v1/shows/search": () => ({ status: 200 }) });

    await expect(fetchMediaSuggestions("show", "dune")).resolves.toEqual([]);
  });

  it("queries the endpoint matching the media type and forwards the signal", async () => {
    const signal = new AbortController().signal;
    const api = stubApiFetch({ "GET /api/v1/movies/search": () => ({ body: [] }) });

    await fetchMediaSuggestions("movie", "dune", signal);

    const calls = api.callsTo("GET /api/v1/movies/search");
    expect(calls).toHaveLength(1);
    expect(calls[0].query.get("query")).toBe("dune");
    expect(calls[0].signal).toBe(signal);
  });

  it("rethrows aborts instead of reporting the search as unavailable", async () => {
    const controller = new AbortController();
    stubApiFetch({
      "GET /api/v1/movies/search": ({ signal }) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () => reject(signal.reason));
        }),
    });

    const pending = fetchMediaSuggestions("movie", "dune", controller.signal);
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });
});
