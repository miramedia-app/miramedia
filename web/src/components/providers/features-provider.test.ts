import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/fetch";
import { stubApiFetch } from "@/test-utils/api-fetch";

import {
  DEFAULT_FEATURES,
  fetchFeatures,
  featuresReady,
  resolveFeatures,
  type Features,
} from "@/components/providers/features-provider";

const sampleFeatures: Features = {
  encodes: true,
  requests: true,
  subtitles: true,
  notifications: false,
  watchlists: false,
  custom_lists: false,
  watch_next: false,
  watch_next_include_specials: true,
  upcoming: false,
  upcoming_default_past_days: 3,
  upcoming_default_future_days: 14,
  continue_watching: true,
  streaming: true,
  downloads: true,
  trakt: true,
  usenet: true,
};

const FAIL_CLOSED_FLAGS = [
  "encodes",
  "requests",
  "subtitles",
  "notifications",
  "watchlists",
  "custom_lists",
  "watch_next",
  "upcoming",
  "continue_watching",
  "streaming",
  "downloads",
  "trakt",
] as const;

describe("fetchFeatures", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("resolves with data when the API replies 200", async () => {
    stubApiFetch({ "GET /api/v1/features": () => ({ body: sampleFeatures }) });
    await expect(fetchFeatures()).resolves.toEqual(sampleFeatures);
  });

  it("throws when the API replies with an error", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubApiFetch({
      "GET /api/v1/features": () => ({ status: 503, body: { detail: "unavailable" } }),
    });
    const err = await fetchFeatures().catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(503);
    expect((err as ApiError).detail).toBe("unavailable");
  });
});

describe("resolveFeatures", () => {
  it("returns data when present even if isError is true", () => {
    expect(resolveFeatures({ data: sampleFeatures, isError: true })).toBe(sampleFeatures);
  });

  it("returns fail-closed flags when data is undefined and isError is true", () => {
    const resolved = resolveFeatures({ data: undefined, isError: true });
    for (const flag of FAIL_CLOSED_FLAGS) {
      expect(resolved[flag]).toBe(false);
    }
  });

  it("returns DEFAULT_FEATURES when data is undefined and not error", () => {
    expect(resolveFeatures({ data: undefined, isError: false })).toEqual(DEFAULT_FEATURES);
  });
});

describe("featuresReady", () => {
  it("is false while pending or on error", () => {
    expect(featuresReady(true, false)).toBe(false);
    expect(featuresReady(false, true)).toBe(false);
    expect(featuresReady(true, true)).toBe(false);
  });

  it("is true only after a settled success", () => {
    expect(featuresReady(false, false)).toBe(true);
  });
});
