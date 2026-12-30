import type { IndexerQueryResult, ReleasePreview } from "@/lib/api/gen/models";

export type SearchHit = IndexerQueryResult | (ReleasePreview & { id?: never; usenet?: false });

/** A preview event cannot provide a download action, even if the server adds fields. */
export function previewHits(items: ReleasePreview[]): SearchHit[] {
  return items.map((item) => ({ ...item, id: undefined, usenet: false }));
}

function ranked(a: SearchHit, b: SearchHit) {
  if (a.score !== b.score) return b.score - a.score;
  if (!!a.usenet !== !!b.usenet) return a.usenet ? -1 : 1;
  if (a.usenet && b.usenet && a.age !== b.age) return (b.age ?? -1) - (a.age ?? -1);
  return (b.seeders ?? 0) - (a.seeders ?? 0) || a.size - b.size || a.title.localeCompare(b.title);
}

/** A later live event for this group is the server's new winning release. */
export function mergeReleases(previous: SearchHit[], incoming: SearchHit[]): SearchHit[] {
  const rows = new Map(previous.map((item) => [item.group_id ?? item.id, item]));
  for (const item of incoming) {
    const key = item.group_id ?? item.id;
    if (!key || (!item.id && rows.get(key)?.id)) continue;
    rows.set(key, item);
  }
  const next = [...rows.values()];
  // Updating a preview or winner leaves the row under the pointer in place.
  return rows.size === previous.length ? next : next.sort(ranked);
}

/** One nonce for this click, including all of its episode and season streams. */
function searchScope() {
  // UUIDv7 carries the start time so queued requests share the same period.
  // getRandomValues also works on the local dashboard over plain HTTP.
  const start = Date.now().toString(16).padStart(12, "0");
  const bytes = crypto.getRandomValues(new Uint8Array(10));
  bytes[0] = (bytes[0] & 15) | 112;
  bytes[2] = (bytes[2] & 63) | 128;
  const hex = start + Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  return [
    hex.slice(0, 8),
    hex.slice(8, 12),
    hex.slice(12, 16),
    hex.slice(16, 20),
    hex.slice(20),
  ].join("-");
}

export function createReleaseSearch() {
  const streams: SearchHit[][] = [];
  return {
    scope: searchScope(),
    update(stream: number, chunk: SearchHit[] | null): SearchHit[] {
      // Every reopen starts a new request. A revoked release may no longer appear.
      streams[stream] = chunk === null ? [] : mergeReleases(streams[stream] ?? [], chunk);
      const active = streams.filter((rows) => rows.length);
      if (active.length <= 1) return active[0] ?? [];

      // Each stream sends its own winner. Keep one complete live action for
      // a pack shared by several selections, even if a preview arrives last.
      const winners = new Map<string, SearchHit>();
      for (const rows of active) {
        for (const item of rows) {
          const key = item.group_id ?? item.id;
          if (!key) continue;
          const prior = winners.get(key);
          if (
            !prior ||
            (item.id && !prior.id) ||
            (!!item.id === !!prior.id && (item.quality - prior.quality || ranked(item, prior)) < 0)
          ) {
            winners.set(key, item);
          }
        }
      }
      return [...winners.values()].sort(ranked);
    },
  };
}

export function selectedRelease(current: IndexerQueryResult, pressed: IndexerQueryResult | null) {
  return pressed && (pressed.group_id ?? pressed.id) === (current.group_id ?? current.id)
    ? pressed.id
    : current.id;
}

export function seenAge(seconds: number) {
  if (seconds < 60) return "just now";
  if (seconds < 3600) return Math.floor(seconds / 60) + " min ago";
  return Math.floor(seconds / 3600) + " h ago";
}
