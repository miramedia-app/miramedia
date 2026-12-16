import { pLimit } from "@/lib/p-limit";

/** One episode search's success body. An HTTP or transport failure throws before this. */
export type SubtitleSearchBody = { downloaded?: string[]; count?: number } | null | undefined;

export type SubtitleSearchHit = {
  downloaded: string[];
  count: number;
};

export type SubtitleSearchCounts = {
  attempted: number;
  downloaded: number;
  empty: number;
  failed: number;
};

export type SubtitleBatchNotice = {
  level: "success" | "info" | "warning" | "error";
  source: "search" | "refresh";
  message: string;
  counts: SubtitleSearchCounts;
};

type Outcome = "downloaded" | "empty" | "failed";

/** A 200 body with count 0 is empty. A missing or malformed body is null. */
export function subtitleSearchHit(body: SubtitleSearchBody): SubtitleSearchHit | null {
  if (body == null) return null;
  const count = body.count;
  if (typeof count !== "number" || !Number.isFinite(count) || count < 0) return null;
  const downloaded = Array.isArray(body.downloaded) ? body.downloaded : [];
  return { count, downloaded };
}

function outcomeForHit(hit: { count: number } | null): Outcome {
  if (
    hit == null ||
    typeof hit.count !== "number" ||
    !Number.isFinite(hit.count) ||
    hit.count < 0
  ) {
    return "failed";
  }
  if (hit.count > 0) return "downloaded";
  return "empty";
}

function tally(outcomes: readonly Outcome[]): SubtitleSearchCounts {
  const counts: SubtitleSearchCounts = {
    attempted: outcomes.length,
    downloaded: 0,
    empty: 0,
    failed: 0,
  };
  for (const outcome of outcomes) counts[outcome] += 1;
  return counts;
}

/**
 * Search every item with bounded concurrency. A thrown search is a transport
 * failure. The returned counts are episodes, not language files.
 */
export async function runSubtitleSearchBatch<T>(
  items: readonly T[],
  searchOne: (item: T) => Promise<{ count: number } | null>,
  options: {
    concurrency: number;
    onProgress?: (started: number, total: number) => void;
  },
): Promise<SubtitleSearchCounts> {
  const total = items.length;
  let started = 0;
  const outcomes = await pLimit(options.concurrency, [...items], async (item) => {
    options.onProgress?.(++started, total);
    try {
      return outcomeForHit(await searchOne(item));
    } catch {
      return "failed" as const;
    }
  });
  return tally(outcomes);
}

function searchNotice(counts: SubtitleSearchCounts): SubtitleBatchNotice {
  const { attempted, downloaded, empty, failed } = counts;
  if (failed > 0 && failed === attempted) {
    return {
      level: "error",
      source: "search",
      message: `Subtitle search failed for all ${attempted} episodes.`,
      counts,
    };
  }
  if (failed > 0) {
    return {
      level: "warning",
      source: "search",
      message: `Downloaded ${downloaded}, no subtitles for ${empty}, failed ${failed} of ${attempted} episodes. Use Search All Missing to retry.`,
      counts,
    };
  }
  if (downloaded === 0) {
    return {
      level: "info",
      source: "search",
      message: `No subtitles found for any of the ${attempted} episodes. Check system logs for details.`,
      counts,
    };
  }
  return {
    level: "success",
    source: "search",
    message: `Downloaded subtitles for ${downloaded}/${attempted} episodes.`,
    counts,
  };
}

/** Search outcome first. A refresh failure is a second notice and does not replace it. */
export function subtitleBatchNotices(
  counts: SubtitleSearchCounts,
  refreshFailed: boolean,
): SubtitleBatchNotice[] {
  const search = searchNotice(counts);
  if (!refreshFailed) return [search];
  return [
    search,
    {
      level: "error",
      source: "refresh",
      message: "Could not refresh subtitle status.",
      counts,
    },
  ];
}
