import { describe, expect, it } from "vitest";

import {
  STATUS_ERROR_MESSAGE,
  STORAGE_HEALTH_COPY,
  STORAGE_HEALTH_ERROR_MESSAGE,
  STORAGE_HEALTH_FORBIDDEN_ACTIONS,
  formatBytes,
  humanizeCron,
  parseStatusTab,
  parseStorageHealthSearch,
  storageHealthAllClear,
  storageHealthFilterParam,
  storageHealthHasMutationControls,
  storageHealthImportsHref,
  storageHealthTitleHref,
  storageHealthUnknownHint,
  storageHealthViewState,
  storagePageSizeOverflow,
  storageSearchQueryProblem,
  volumeUsedPercent,
} from "@/lib/status";

import storageSearchCorpus from "./fixtures/storage-search-cases.json";

describe("storageHealthViewState", () => {
  it("keeps pending summary unknown instead of claiming zero", () => {
    const view = storageHealthViewState({
      isPending: true,
      isError: false,
      data: null,
    });
    expect(view).toEqual({ status: "pending" });
  });

  it("renders a safe terminal failure without backend details", () => {
    const view = storageHealthViewState({
      isPending: false,
      isError: true,
      data: null,
    });
    expect(view).toEqual({ status: "error", message: STORAGE_HEALTH_ERROR_MESSAGE });
  });

  it("does not coerce unknown counts to healthy", () => {
    const view = storageHealthViewState({
      isPending: false,
      isError: false,
      data: {
        imported: 10,
        healthy: 0,
        unknown: 10,
        corrupt: 0,
        orphaned: 0,
        pending: 0,
        missing: null,
      },
    });
    expect(view.status).toBe("success");
    if (view.status === "success") {
      expect(view.counts.unknown).toBe(10);
      expect(view.counts.healthy).toBe(0);
      expect(view.counts.missing).toBeNull();
    }
  });

  it("materializes OpenAPI-optional missing as explicit null", () => {
    const view = storageHealthViewState({
      isPending: false,
      isError: false,
      data: {
        imported: 1,
        healthy: 1,
        unknown: 0,
        corrupt: 0,
        orphaned: 0,
        pending: 0,
      },
    });
    expect(view.status).toBe("success");
    if (view.status === "success") {
      expect(view.counts.missing).toBeNull();
    }
  });
});

describe("parseStorageHealthSearch", () => {
  it("reads page, facets, search, detail, and tab from the URL", () => {
    const params = new URLSearchParams();
    params.set("tab", "database");
    params.set("p", "2");
    params.set("ps", "50");
    params.set("f", "state:corrupt&media_type:show");
    params.set("q", "Sev");
    params.set("mt", "show");
    params.set("fid", "abc");
    const parsed = parseStorageHealthSearch(params);
    expect(parsed.tab).toBe("database");
    expect(parsed.page).toBe(2);
    expect(parsed.offset).toBe(50);
    expect(parsed.limit).toBe(50);
    expect(parsed.state).toBe("corrupt");
    expect(parsed.mediaType).toBe("show");
    expect(parsed.q).toBe("Sev");
    expect(parsed.detailMediaType).toBe("show");
    expect(parsed.detailFileId).toBe("abc");
  });

  it("caps page size at 100", () => {
    const parsed = parseStorageHealthSearch(new URLSearchParams("ps=200"));
    expect(parsed.limit).toBe(100);
  });

  it("ignores a lone percent escape on state and keeps a valid media type", () => {
    const params = new URLSearchParams();
    params.set("tab", "database");
    params.set("p", "2");
    params.set("ps", "50");
    params.set("f", "state:%&media_type:show");
    params.set("q", "Sev");
    params.set("mt", "show");
    params.set("fid", "abc");
    expect(() => parseStorageHealthSearch(params)).not.toThrow();
    const parsed = parseStorageHealthSearch(params);
    expect(parsed.state).toBeUndefined();
    expect(parsed.mediaType).toBe("show");
    expect(parsed.tab).toBe("database");
    expect(parsed.page).toBe(2);
    expect(parsed.pageSize).toBe(50);
    expect(parsed.offset).toBe(50);
    expect(parsed.limit).toBe(50);
    expect(parsed.q).toBe("Sev");
    expect(parsed.detailMediaType).toBe("show");
    expect(parsed.detailFileId).toBe("abc");
  });

  it("ignores an incomplete media type escape and keeps a valid state", () => {
    const params = new URLSearchParams();
    params.set("f", "state:corrupt&media_type:%2");
    params.set("p", "2");
    params.set("ps", "200");
    params.set("q", "Sev");
    params.set("mt", "movie");
    params.set("fid", "abc");
    expect(() => parseStorageHealthSearch(params)).not.toThrow();
    const parsed = parseStorageHealthSearch(params);
    expect(parsed.state).toBe("corrupt");
    expect(parsed.mediaType).toBeUndefined();
    expect(parsed.tab).toBe("storage");
    expect(parsed.page).toBe(2);
    expect(parsed.pageSize).toBe(100);
    expect(parsed.offset).toBe(100);
    expect(parsed.limit).toBe(100);
    expect(parsed.q).toBe("Sev");
    expect(parsed.detailMediaType).toBe("movie");
    expect(parsed.detailFileId).toBe("abc");
  });

  it("ignores bad hex and malformed UTF-8 without adopting them as filters", () => {
    for (const filter of [
      "state:%2G&media_type:movie",
      "state:%FF&media_type:show",
      "state:%80&media_type:show",
      "state:pending&media_type:%C0%80",
    ]) {
      const params = new URLSearchParams();
      params.set("f", filter);
      expect(() => parseStorageHealthSearch(params)).not.toThrow();
    }

    const badState = new URLSearchParams();
    badState.set("tab", "encode");
    badState.set("f", "state:%FF&media_type:show");
    const parsedState = parseStorageHealthSearch(badState);
    expect(parsedState.state).toBeUndefined();
    expect(parsedState.mediaType).toBe("show");
    expect(parsedState.tab).toBe("encode");

    const badType = new URLSearchParams();
    badType.set("f", "state:orphaned&media_type:%C0%80");
    const parsedType = parseStorageHealthSearch(badType);
    expect(parsedType.state).toBe("orphaned");
    expect(parsedType.mediaType).toBeUndefined();
    expect(parsedType.tab).toBe("storage");
  });

  it("ignores an unknown facet when its value is malformed", () => {
    const params = new URLSearchParams();
    params.set("f", "library:%ZZ&state:healthy&media_type:movie");
    expect(() => parseStorageHealthSearch(params)).not.toThrow();
    const parsed = parseStorageHealthSearch(params);
    expect(parsed.state).toBe("healthy");
    expect(parsed.mediaType).toBe("movie");
  });

  it("decodes a valid percent-encoded token and keeps only the first value", () => {
    const encoded = new URLSearchParams();
    encoded.set("f", "state:%63orrupt,pending&media_type:%73how,movie");
    const parsedEncoded = parseStorageHealthSearch(encoded);
    expect(parsedEncoded.state).toBe("corrupt");
    expect(parsedEncoded.mediaType).toBe("show");

    const malformedFirst = new URLSearchParams();
    malformedFirst.set("f", "state:%ZZ,corrupt&media_type:%,show");
    expect(() => parseStorageHealthSearch(malformedFirst)).not.toThrow();
    const parsedFirst = parseStorageHealthSearch(malformedFirst);
    expect(parsedFirst.state).toBeUndefined();
    expect(parsedFirst.mediaType).toBeUndefined();

    const malformedLater = new URLSearchParams();
    malformedLater.set("f", "state:pending,%FF&media_type:movie,%");
    expect(() => parseStorageHealthSearch(malformedLater)).not.toThrow();
    const parsedLater = parseStorageHealthSearch(malformedLater);
    expect(parsedLater.state).toBe("pending");
    expect(parsedLater.mediaType).toBe("movie");
  });

  it("ignores negated facets and empty values", () => {
    const negated = new URLSearchParams();
    negated.set("f", "!state:%&!media_type:%FF&media_type:show");
    expect(() => parseStorageHealthSearch(negated)).not.toThrow();
    const parsedNegated = parseStorageHealthSearch(negated);
    expect(parsedNegated.state).toBeUndefined();
    expect(parsedNegated.mediaType).toBe("show");

    const empty = new URLSearchParams();
    empty.set("tab", "scheduler");
    empty.set("f", "state:&media_type:");
    expect(() => parseStorageHealthSearch(empty)).not.toThrow();
    const parsedEmpty = parseStorageHealthSearch(empty);
    expect(parsedEmpty.state).toBeUndefined();
    expect(parsedEmpty.mediaType).toBeUndefined();
    expect(parsedEmpty.tab).toBe("scheduler");
  });

  it("keeps valid filters through a serialized URL round trip", () => {
    const params = new URLSearchParams();
    params.set("tab", "blocked");
    params.set("p", "2");
    params.set("ps", "50");
    params.set("q", "Sev");
    params.set("mt", "show");
    params.set("fid", "abc");
    params.set("f", "state:%C0%80&media_type:%73how&extra:%");
    const roundTrip = new URLSearchParams(params.toString());
    expect(roundTrip.get("f")).toBe("state:%C0%80&media_type:%73how&extra:%");
    expect(() => parseStorageHealthSearch(roundTrip)).not.toThrow();
    const parsed = parseStorageHealthSearch(roundTrip);
    expect(parsed.state).toBeUndefined();
    expect(parsed.mediaType).toBe("show");
    expect(parsed.tab).toBe("blocked");
    expect(parsed.page).toBe(2);
    expect(parsed.pageSize).toBe(50);
    expect(parsed.offset).toBe(50);
    expect(parsed.limit).toBe(50);
    expect(parsed.q).toBe("Sev");
    expect(parsed.detailMediaType).toBe("show");
    expect(parsed.detailFileId).toBe("abc");
  });
});

type CorpusQuery = string | { repeat: string; count: number };

function corpusQuery(q: CorpusQuery): string {
  return typeof q === "string" ? q : q.repeat.repeat(q.count);
}

/** The pre-691 browser search: lowercase substring of the title or the episode label. */
function browserMatches(needle: string): string[] {
  const lower = needle.toLowerCase();
  return storageSearchCorpus.files
    .filter(
      (f) =>
        f.media_title.toLowerCase().includes(lower) ||
        (f.episode ?? "").toLowerCase().includes(lower),
    )
    .map((f) => f.key);
}

describe("storage search corpus", () => {
  it.each(storageSearchCorpus.matching_cases.map((c) => [c.id, c] as const))(
    "%s: the client request keeps the browser's search meaning",
    (_, c) => {
      const raw = corpusQuery(c.q);
      const needle = parseStorageHealthSearch(new URLSearchParams({ q: raw })).q;
      const problem = storageSearchQueryProblem(needle);
      const target = c.selected_target;
      if (target.outcome === "no_predicate") {
        expect(needle).toBeUndefined();
      } else if (target.outcome === "reject_422") {
        // Never sent: trimmed away (only a direct API call sees the raw text) or guarded.
        expect(needle === undefined || problem !== null).toBe(true);
      } else {
        expect(problem).toBeNull();
        expect(browserMatches(needle!).sort()).toEqual([...target.match_keys!].sort());
      }
    },
  );

  it("guards on code points and NUL", () => {
    expect(storageSearchQueryProblem("😀".repeat(200))).toBeNull();
    expect(storageSearchQueryProblem("😀".repeat(201))).toBe("too_long");
    expect(storageSearchQueryProblem("a".repeat(201))).toBe("too_long");
    expect(storageSearchQueryProblem("al\u0000pha")).toBe("nul");
    expect(storageSearchQueryProblem(undefined)).toBeNull();
  });
});

describe("storagePageSizeOverflow", () => {
  it("flags only a raw page size above the server limit", () => {
    expect(storagePageSizeOverflow(new URLSearchParams("ps=500"))).toBe(true);
    expect(storagePageSizeOverflow(new URLSearchParams("ps=101x"))).toBe(true);
    expect(storagePageSizeOverflow(new URLSearchParams("ps=100"))).toBe(false);
    expect(storagePageSizeOverflow(new URLSearchParams("ps=abc"))).toBe(false);
    expect(storagePageSizeOverflow(new URLSearchParams(""))).toBe(false);
  });
});

describe("parseStatusTab", () => {
  it("defaults to storage and rejects unknown tabs", () => {
    expect(parseStatusTab(new URLSearchParams())).toBe("storage");
    expect(parseStatusTab(new URLSearchParams("tab=scheduler"))).toBe("scheduler");
    expect(parseStatusTab(new URLSearchParams("tab=nope"))).toBe("storage");
  });
});

describe("storage health copy", () => {
  it("does not advertise repair actions", () => {
    const haystack = [
      STORAGE_HEALTH_COPY.missingNote,
      STORAGE_HEALTH_COPY.integrityOff,
      STORAGE_HEALTH_COPY.integrityOnUnknown,
      STORAGE_HEALTH_COPY.allClear,
      STORAGE_HEALTH_COPY.inaccessible,
      STORAGE_HEALTH_COPY.hashingDisabled,
      STATUS_ERROR_MESSAGE,
      ...STORAGE_HEALTH_FORBIDDEN_ACTIONS,
    ].join(" ");
    expect(storageHealthHasMutationControls(haystack)).toBe(true);
    expect(
      storageHealthHasMutationControls(
        [
          STORAGE_HEALTH_COPY.missingNote,
          STORAGE_HEALTH_COPY.integrityOff,
          STORAGE_HEALTH_COPY.integrityOnUnknown,
          STORAGE_HEALTH_COPY.allClear,
          STORAGE_HEALTH_COPY.inaccessible,
          STORAGE_HEALTH_COPY.hashingDisabled,
          STATUS_ERROR_MESSAGE,
        ].join(" "),
      ),
    ).toBe(false);
  });

  it("treats integrity-off unknown as informational", () => {
    expect(storageHealthUnknownHint({ integrityEnabled: false, unknown: 4 })).toBe(
      STORAGE_HEALTH_COPY.integrityOff,
    );
    expect(storageHealthUnknownHint({ integrityEnabled: true, unknown: 4 })).toBe(
      STORAGE_HEALTH_COPY.integrityOnUnknown,
    );
    expect(storageHealthUnknownHint({ integrityEnabled: true, unknown: 0 })).toBeNull();
  });

  it("links pending recovery to Imports and titles to existing pages", () => {
    expect(storageHealthImportsHref()).toBe("/dashboard/imports");
    expect(storageHealthTitleHref("show", "s1")).toBe("/dashboard/shows/s1");
    expect(storageHealthTitleHref("movie", "m1")).toBe("/dashboard/movies/m1");
  });

  it("builds a DataList filter param for summary-card drill-down", () => {
    expect(storageHealthFilterParam({ state: "pending" })).toBe("state:pending");
    expect(
      storageHealthAllClear({
        imported: 0,
        healthy: 0,
        unknown: 0,
        corrupt: 0,
        orphaned: 0,
        pending: 0,
        missing: null,
      }),
    ).toBe(true);
  });
});

describe("formatBytes", () => {
  it("formats common sizes and blanks invalid values", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(10 * 1024 * 1024)).toBe("10 MB");
    expect(formatBytes(null)).toBe("—");
    expect(formatBytes(-1)).toBe("—");
  });
});

describe("volumeUsedPercent", () => {
  it("returns a 0-100 share when totals are known", () => {
    expect(volumeUsedPercent({ used_bytes: 25, total_bytes: 100 })).toBe(25);
    expect(volumeUsedPercent({ used_bytes: null, total_bytes: 100 })).toBeNull();
    expect(volumeUsedPercent({ used_bytes: 1, total_bytes: 0 })).toBeNull();
  });
});

describe("humanizeCron", () => {
  it("describes the schedules MiraMedia actually uses", () => {
    expect(humanizeCron("* * * * *")).toBe("Every minute");
    expect(humanizeCron("*/5 * * * *")).toBe("Every 5 minutes");
    expect(humanizeCron("0 */6 * * *")).toBe("Every 6 hours");
    expect(humanizeCron("0 3 * * *")).toBe("Daily at 03:00");
    expect(humanizeCron("0 0 * * 1")).toBe("Weekly on Monday at 00:00");
    expect(humanizeCron(null)).toBe("—");
  });
});

describe("status page source", () => {
  it("does not mount repair or mutation controls", async () => {
    const { readFile } = await import("node:fs/promises");
    const source = await readFile(
      new URL("../app/(dashboard)/dashboard/system/status/storage-panel.tsx", import.meta.url),
      "utf8",
    );
    expect(source).not.toMatch(/ImportRowActions|resolveIntegrity|rebaseline|reimport|reacquire/);
  });
});

it("accepts encode status tab", () => {
  expect(parseStatusTab(new URLSearchParams("tab=encode"))).toBe("encode");
});
