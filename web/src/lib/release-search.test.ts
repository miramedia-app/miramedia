import { describe, expect, it } from "vitest";

import type { IndexerQueryResult, ReleasePreview } from "@/lib/api/gen/models";
import { createReleaseSearch, mergeReleases, previewHits, selectedRelease } from "./release-search";

const preview: ReleasePreview = {
  title: "Sintel.2010.1080p.x264",
  group_id: "group-a",
  indexer: "A",
  size: 1_234_567,
  score: 500,
  age: 1,
  quality: 2,
  season: [],
  episode: [],
  seeders: null,
  seen_seconds: 120,
  source_count: 2,
};

const live: IndexerQueryResult = {
  title: preview.title,
  group_id: preview.group_id,
  id: "result-a",
  usenet: false,
  flags: [],
  size: preview.size,
  score: 501,
  age: 1,
  quality: 2,
  season: [],
  episode: [],
  seeders: 10,
  indexer: "B",
};

describe("release stream updates", () => {
  it("keeps one pack across two episodes and clears only the stream that reopens", () => {
    const started = Date.now();
    const search = createReleaseSearch();
    const scopeStart = Number.parseInt(search.scope.slice(0, 13).replace("-", ""), 16);
    expect(scopeStart).toBeGreaterThanOrEqual(started);
    expect(scopeStart).toBeLessThanOrEqual(Date.now());
    const lower = { ...live, id: "another-provider", score: 100 };
    const other = { ...live, group_id: "other", id: "other" };
    expect(search.update(0, [live, other])).toHaveLength(2);
    expect(search.update(1, [lower])).toEqual([live, other]);
    expect(search.update(0, null)).toEqual([lower]);
    expect(search.update(0, previewHits([preview]))).toEqual([lower]);
    expect(search.update(0, [live])).toEqual([live]);
    expect(search.update(1, null)).toEqual([live]);
    expect(createReleaseSearch().scope).not.toBe(search.scope);
  });

  it("drops stale previews and actions before accepting a restarted search", () => {
    const search = createReleaseSearch();
    search.update(0, previewHits([preview]));
    expect(search.update(0, [live])).toEqual([live]);
    expect(search.update(0, null)).toEqual([]);
    const fresh = { ...live, group_id: "new-group", id: "another-action" };
    expect(search.update(0, [fresh])).toEqual([fresh]);
  });

  it("keeps two equal-looking releases with different payloads", () => {
    const other = { ...live, id: "result-b", group_id: "group-b" };
    expect(mergeReleases([], [live, other])).toEqual([live, other]);
    const a = { ...live, group_id: undefined };
    const b = { ...other, group_id: undefined };
    expect(mergeReleases([], [a, b, a])).toEqual([a, b]);
  });

  it("replaces the preview in place and ignores a late preview", () => {
    const other = { ...live, id: "result-b", group_id: "group-b" };
    const hits = mergeReleases([other], previewHits([preview]));
    const observed = { ...live, score: 800 };
    const updated = mergeReleases(hits, [observed]);
    expect(updated).toEqual([other, observed]);
    expect(mergeReleases(updated, previewHits([preview]))).toEqual(updated);
  });

  it("never inherits an action from a malformed preview", () => {
    const payload = { ...preview, id: "never-download" };
    expect(previewHits([payload])[0].id).toBeUndefined();
  });

  it("keeps a pending click on the original action while the winner changes", () => {
    const replacement = { ...live, id: "new-identifier", indexer: "C" };
    expect(mergeReleases([live], [replacement])).toEqual([replacement]);
    expect(selectedRelease(replacement, live)).toBe(live.id);
    expect(selectedRelease(replacement, null)).toBe(replacement.id);
    expect(selectedRelease(replacement, { ...live, group_id: "different" })).toBe(replacement.id);
  });
});
