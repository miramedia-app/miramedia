import { describe, expect, it } from "vitest";

import {
  runSubtitleSearchBatch,
  subtitleBatchNotices,
  subtitleSearchHit,
  type SubtitleSearchCounts,
} from "@/lib/subtitle-search-batch";

function expectBalanced(counts: SubtitleSearchCounts) {
  expect(counts.downloaded + counts.empty + counts.failed).toBe(counts.attempted);
}

describe("subtitleSearchHit", () => {
  it("keeps a 200 body with count 0 as an empty hit", () => {
    expect(subtitleSearchHit({ downloaded: [], count: 0 })).toEqual({ downloaded: [], count: 0 });
  });

  it("keeps a 200 body that downloaded language files", () => {
    expect(subtitleSearchHit({ downloaded: ["en", "es"], count: 2 })).toEqual({
      downloaded: ["en", "es"],
      count: 2,
    });
  });

  it("rejects a 200 response with no body", () => {
    expect(subtitleSearchHit(undefined)).toBeNull();
    expect(subtitleSearchHit(null)).toBeNull();
  });

  it("rejects a body without a valid count", () => {
    expect(subtitleSearchHit({ downloaded: [] })).toBeNull();
    expect(subtitleSearchHit({ count: -1 })).toBeNull();
  });
});

describe("runSubtitleSearchBatch", () => {
  it("counts episodes that downloaded subtitles, not language files", async () => {
    const counts = await runSubtitleSearchBatch([2, 5, 1], async (count) => ({ count }), {
      concurrency: 5,
    });

    expect(counts).toEqual({ attempted: 3, downloaded: 3, empty: 0, failed: 0 });
    expectBalanced(counts);
    expect(subtitleBatchNotices(counts, false)[0]).toMatchObject({
      level: "success",
      source: "search",
      counts,
    });
  });

  it("counts a 200 count of 0 as empty", async () => {
    const hit = subtitleSearchHit({ downloaded: [], count: 0 });
    const counts = await runSubtitleSearchBatch([hit, hit], async (value) => value, {
      concurrency: 5,
    });

    expect(counts).toEqual({ attempted: 2, downloaded: 0, empty: 2, failed: 0 });
    expect(subtitleBatchNotices(counts, false)[0]?.level).toBe("info");
  });

  it("counts a missing body as failed", async () => {
    const hit = subtitleSearchHit(undefined);
    const counts = await runSubtitleSearchBatch(["a", "b", "c"], async () => hit, {
      concurrency: 5,
    });

    expect(hit).toBeNull();
    expect(counts).toEqual({ attempted: 3, downloaded: 0, empty: 0, failed: 3 });
    expect(subtitleBatchNotices(counts, false)[0]?.level).toBe("error");
  });

  it("counts transport failures as failed and still finishes every episode", async () => {
    const seen: string[] = [];
    const counts = await runSubtitleSearchBatch(
      ["a", "b", "c"],
      async (id) => {
        seen.push(id);
        throw new TypeError("Failed to fetch");
      },
      { concurrency: 5 },
    );

    expect(seen).toEqual(["a", "b", "c"]);
    expect(counts).toEqual({ attempted: 3, downloaded: 0, empty: 0, failed: 3 });
    expectBalanced(counts);
    expect(subtitleBatchNotices(counts, false)[0]?.level).toBe("error");
  });

  it("tallies mixed outcomes when completion order differs from input order", async () => {
    let releaseSlow: () => void = () => {};
    const slowGate = new Promise<void>((resolve) => {
      releaseSlow = resolve;
    });
    const finished: string[] = [];
    const pending = runSubtitleSearchBatch(
      ["slow", "transport", "empty", "http"],
      async (id) => {
        if (id === "slow") await slowGate;
        finished.push(id);
        if (id === "slow") return { count: 4 };
        if (id === "transport") throw new TypeError("Failed to fetch");
        if (id === "empty") return { count: 0 };
        return subtitleSearchHit(undefined);
      },
      { concurrency: 4 },
    );

    expect(finished).toEqual(["transport", "empty", "http"]);
    releaseSlow();
    const counts = await pending;

    expect(finished).toEqual(["transport", "empty", "http", "slow"]);
    expect(counts).toEqual({ attempted: 4, downloaded: 1, empty: 1, failed: 2 });
    expectBalanced(counts);
    const [notice] = subtitleBatchNotices(counts, false);
    expect(notice?.level).toBe("warning");
    expect(notice?.source).toBe("search");
    expect(notice?.message).toContain("1");
    expect(notice?.message).toContain("2");
    expect(notice?.counts).toEqual(counts);
  });

  it("does not exceed the concurrency limit", async () => {
    let inFlight = 0;
    let peak = 0;
    const items = Array.from({ length: 12 }, (_, index) => index);
    const counts = await runSubtitleSearchBatch(
      items,
      async () => {
        inFlight += 1;
        peak = Math.max(peak, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight -= 1;
        return { count: 1 };
      },
      { concurrency: 2 },
    );

    expect(peak).toBe(2);
    expect(counts.attempted).toBe(items.length);
    expect(counts.downloaded).toBe(items.length);
  });

  it("keeps the season search limit of 5 searches in flight", async () => {
    let inFlight = 0;
    let peak = 0;
    const items = Array.from({ length: 20 }, (_, index) => index);
    await runSubtitleSearchBatch(
      items,
      async () => {
        inFlight += 1;
        peak = Math.max(peak, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight -= 1;
        return { count: 0 };
      },
      { concurrency: 5 },
    );

    expect(peak).toBe(5);
  });

  it("reports a completion count for every episode", async () => {
    const started: number[] = [];
    let finished = 0;
    const counts = await runSubtitleSearchBatch(
      ["ok", "empty", "fail"],
      async (id) => {
        try {
          if (id === "fail") return null;
          if (id === "empty") return { count: 0 };
          return { count: 1 };
        } finally {
          finished += 1;
        }
      },
      {
        concurrency: 5,
        onProgress: (position) => started.push(position),
      },
    );

    expect(started).toEqual([1, 2, 3]);
    expect(finished).toBe(3);
    expect(counts.attempted).toBe(finished);
    expectBalanced(counts);
  });
});

describe("subtitleBatchNotices", () => {
  it("uses success when every failure count is zero and some episodes downloaded", () => {
    const counts: SubtitleSearchCounts = {
      attempted: 5,
      downloaded: 2,
      empty: 3,
      failed: 0,
    };

    const [notice] = subtitleBatchNotices(counts, false);
    expect(notice).toMatchObject({ level: "success", source: "search", counts });
    expect(notice?.message).toContain(`${counts.downloaded}/${counts.attempted}`);
  });

  it("uses the no-subtitles notice only when every episode is empty", () => {
    const counts: SubtitleSearchCounts = {
      attempted: 4,
      downloaded: 0,
      empty: 4,
      failed: 0,
    };

    expect(subtitleBatchNotices(counts, false)[0]).toMatchObject({
      level: "info",
      source: "search",
      counts,
    });
  });

  it("uses a partial notice when some episodes fail and none download", () => {
    const counts: SubtitleSearchCounts = {
      attempted: 3,
      downloaded: 0,
      empty: 2,
      failed: 1,
    };
    const [notice] = subtitleBatchNotices(counts, false);

    expect(notice?.level).toBe("warning");
    expect(notice?.message).toContain("0");
    expect(notice?.message).toContain("2");
    expect(notice?.message).toContain("1");
    expect(notice?.counts).toEqual(counts);
  });

  it("keeps the search notice when status refresh fails", () => {
    const counts: SubtitleSearchCounts = {
      attempted: 2,
      downloaded: 2,
      empty: 0,
      failed: 0,
    };
    const notices = subtitleBatchNotices(counts, true);

    expect(notices.map((notice) => notice.level)).toEqual(["success", "error"]);
    expect(notices.map((notice) => notice.source)).toEqual(["search", "refresh"]);
    expect(notices[0]?.counts).toEqual(counts);
    expect(notices[1]?.counts).toEqual(counts);
  });

  it("keeps an all-failed search notice when status refresh also fails", () => {
    const counts: SubtitleSearchCounts = {
      attempted: 2,
      downloaded: 0,
      empty: 0,
      failed: 2,
    };
    const notices = subtitleBatchNotices(counts, false);
    const withRefresh = subtitleBatchNotices(counts, true);

    expect(notices[0]?.level).toBe("error");
    expect(withRefresh[0]).toEqual(notices[0]);
    expect(withRefresh[1]).toMatchObject({ level: "error", source: "refresh", counts });
  });
});
