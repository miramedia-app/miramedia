import { describe, expect, it } from "vitest";

import type { ComparePreviewHeader, ComparePreviewItem } from "@/lib/encode-preview-compare";
import {
  loadComparePreviewList,
  loadStoredPreviewComparison,
  type CompareItemsPage,
  type CompareTransport,
} from "@/lib/encode-preview-compare-load";

const LEFT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const RIGHT_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const MOVIE_A = "cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const MOVIE_B = "dddddddd-dddd-4ddd-8ddd-dddddddddddd";

function policy(maxHeight = 1080) {
  return {
    target_video_codec: "h264",
    target_audio_codec: "aac",
    target_container: "mp4",
    max_height: maxHeight,
    reencode_hdr: false,
    max_concurrent: 1,
    window_start: "",
    window_end: "",
    scan_interval_hours: 24,
    replace_only_if_smaller: false,
    crf: 20,
    preset: "medium",
  };
}

function header(
  previewId: string,
  overrides: Partial<ComparePreviewHeader> = {},
): ComparePreviewHeader {
  return {
    owner_user_id: "11111111-1111-4111-8111-111111111111",
    kind: null,
    limit_files: 2000,
    time_budget_seconds: 1800,
    created_at: previewId === LEFT_ID ? "2026-10-16T12:00:00Z" : "2026-10-16T13:00:00Z",
    queued_at: previewId === LEFT_ID ? "2026-10-16T12:00:00Z" : "2026-10-16T13:00:00Z",
    started_at: previewId === LEFT_ID ? "2026-10-16T12:00:01Z" : "2026-10-16T13:00:01Z",
    finished_at: previewId === LEFT_ID ? "2026-10-16T12:05:00Z" : "2026-10-16T13:05:00Z",
    retain_until: "2026-10-17T12:05:00Z",
    expired_at: null,
    policy: policy(),
    wrapper_status: null,
    engine_status: "completed",
    cancel_state: "none",
    terminal: true,
    processed_count: 1,
    counts: { matches: 1, skipped_hdr: 0, would_encode: 0, probe_failed: 0, source_missing: 0 },
    counts_complete: true,
    truncated: false,
    truncation_reason: null,
    caveats: [
      "may_be_stale",
      "embedded_subtitles_unknown",
      "audio_channels_unknown",
      "hardlink_not_detected",
      "embedded_subtitles_not_preserved",
    ],
    failure_reason: null,
    failure_class: null,
    schema_version: 1,
    ...overrides,
    preview_id: previewId,
  };
}

function movie(
  fileId: string,
  disposition: ComparePreviewItem["disposition"] = "matches",
): ComparePreviewItem {
  return {
    kind: "movie",
    file_id: fileId,
    disposition,
    mismatch_reason: disposition === "would_encode" ? "codec" : null,
    source_size_bytes: 100,
    hardlink_count: 1,
    embedded_subtitles: 0,
    probed: {
      video_codec: disposition === "would_encode" ? "hevc" : "h264",
      audio_codec: "aac",
      container: "mp4",
      height: 720,
      hdr: false,
      source: "mediainfo",
    },
    track_changes:
      disposition === "would_encode"
        ? {
            video_codec: "h264",
            downscale: false,
            audio: "reencode_all_mapped_audio_to_aac_stereo",
            container: "mp4",
            embedded_subtitles_preserved: false,
          }
        : null,
    caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
    error_class: null,
  };
}

type ScriptStep =
  | {
      kind: "header";
      side: "left" | "right";
      status: number;
      header?: ComparePreviewHeader;
      secret?: string;
    }
  | {
      kind: "items";
      side: "left" | "right";
      offset: number;
      limit: number;
      status: number;
      items?: ComparePreviewItem[];
      total?: number;
    };

function scripted(steps: ScriptStep[], abortAfter?: number) {
  const controller = new AbortController();
  let index = 0;
  let inFlight = 0;
  let maxInFlight = 0;
  const transport: CompareTransport = {
    async list() {
      throw new Error("comparison load requested a list");
    },
    async header({ previewId, signal }) {
      if (signal !== controller.signal) throw new Error("header signal was not forwarded");
      const step = take("header", previewId);
      if (step.kind !== "header") throw new Error("header step missing");
      if (abortAfter != null && index >= abortAfter) controller.abort();
      if (step.status !== 200)
        return {
          status: step.status,
          data: step.secret
            ? ({ secret: step.secret } as unknown as ComparePreviewHeader)
            : undefined,
        };
      return { status: 200, data: step.header };
    },
    async items({ previewId, offset, limit, signal }) {
      if (signal !== controller.signal) throw new Error("items signal was not forwarded");
      inFlight += 1;
      maxInFlight = Math.max(maxInFlight, inFlight);
      try {
        const step = take("items", previewId);
        if (step.kind !== "items" || step.offset !== offset || step.limit !== limit) {
          throw new Error(`item request ${previewId} ${offset} ${limit} did not match the script`);
        }
        if (abortAfter != null && index >= abortAfter) controller.abort();
        const page: CompareItemsPage = {
          preview_id: previewId,
          items: step.items ?? [],
          total: step.total ?? step.items?.length ?? 0,
          offset,
          limit,
        };
        return { status: step.status, data: step.status === 200 ? page : undefined };
      } finally {
        inFlight -= 1;
      }
    },
  };

  function take(kind: ScriptStep["kind"], previewId: string): ScriptStep {
    const step = steps[index];
    index += 1;
    if (!step) throw new Error(`unexpected ${kind} for ${previewId} at call ${index}`);
    const side = previewId === LEFT_ID ? "left" : previewId === RIGHT_ID ? "right" : "other";
    if (step.kind !== kind || step.side !== side) {
      throw new Error(`call ${index} expected ${step.kind} ${step.side}, received ${kind} ${side}`);
    }
    return step;
  }

  return {
    controller,
    transport,
    calls: () => index,
    maxInFlight: () => maxInFlight,
  };
}

function counts(matches: number) {
  return { matches, skipped_hdr: 0, would_encode: 0, probe_failed: 0, source_missing: 0 };
}

describe("loadStoredPreviewComparison", () => {
  it("unavailable_read_failure hides the response body and does not read items", async () => {
    const run = scripted([
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 503, secret: "SECRET_BODY_TEXT" },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
    });
    expect(result.comparison.outcome).toBe("unavailable");
    expect(result.comparison.reason).toBe("store_unavailable");
    expect(result.comparison.tallies).toBeNull();
    expect(result.comparison.rows).toEqual([]);
    expect(result.pureFunctionCalls).toBe(0);
    expect(result.itemRequestCount).toBe(0);
    expect(result.requestCount).toBe(2);
    expect(JSON.stringify(result.comparison)).not.toContain("SECRET_BODY_TEXT");
    expect(result.comparison.shows_response_body).toBe(false);
  });

  it("unavailable_report_not_visible uses the same unavailable tallies", async () => {
    const run = scripted([
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 404, secret: "MISSING_BODY" },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
    });
    expect(result.comparison.outcome).toBe("unavailable");
    expect(result.comparison.reason).toBe("report_not_visible");
    expect(result.comparison.tallies).toBeNull();
    expect(result.pureFunctionCalls).toBe(0);
    expect(result.itemRequestCount).toBe(0);
    expect(JSON.stringify(result)).not.toContain("MISSING_BODY");
    expect(JSON.stringify(result.comparison)).not.toContain(MOVIE_A);
  });

  it("unavailable_deleted_during_paging discards the first buffer and stops", async () => {
    const run = scripted([
      {
        kind: "header",
        side: "left",
        status: 200,
        header: header(LEFT_ID, { processed_count: 3, counts: counts(3) }),
      },
      {
        kind: "header",
        side: "right",
        status: 200,
        header: header(RIGHT_ID, { processed_count: 1, counts: counts(1) }),
      },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 2,
        status: 200,
        items: [movie(MOVIE_A), movie(MOVIE_B)],
        total: 3,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 2,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      { kind: "items", side: "left", offset: 2, limit: 2, status: 200, items: [], total: 0 },
      {
        kind: "header",
        side: "left",
        status: 200,
        header: header(LEFT_ID, { wrapper_status: "expired", expired_at: "2026-10-17T12:30:00Z" }),
      },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
      fetchLimit: 2,
    });
    expect(result.comparison.outcome).toBe("unavailable");
    expect(result.comparison.reason).toBe("expired");
    expect(result.comparison.tallies).toBeNull();
    expect(result.pureFunctionCalls).toBe(0);
    expect(result.buffersDiscarded).toEqual([1]);
    expect(result.discardedBuffersUsedInResult).toBe(false);
    expect(result.thirdAttemptStarted).toBe(false);
    expect(result.kept).toBeNull();
    expect(run.calls()).toBe(6);
    expect(JSON.stringify(result.comparison)).not.toContain(MOVIE_A);
    expect(run.maxInFlight()).toBeLessThanOrEqual(2);
  });

  it("incomplete_cancelled aborts after the first item pages", async () => {
    const run = scripted(
      [
        {
          kind: "header",
          side: "left",
          status: 200,
          header: header(LEFT_ID, { processed_count: 3, counts: counts(3) }),
        },
        {
          kind: "header",
          side: "right",
          status: 200,
          header: header(RIGHT_ID, { processed_count: 3, counts: counts(3) }),
        },
        {
          kind: "items",
          side: "left",
          offset: 0,
          limit: 2,
          status: 200,
          items: [movie(MOVIE_A), movie(MOVIE_B)],
          total: 3,
        },
        {
          kind: "items",
          side: "right",
          offset: 0,
          limit: 2,
          status: 200,
          items: [movie(MOVIE_A), movie(MOVIE_B)],
          total: 3,
        },
      ],
      4,
    );
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
      fetchLimit: 2,
    });
    expect(result.comparison.outcome).toBe("incomplete");
    expect(result.comparison.reason).toBe("cancelled");
    expect(result.comparison.tallies).toBeNull();
    expect(result.pureFunctionCalls).toBe(0);
    expect(result.buffersDiscarded).toEqual([1]);
    expect(result.discardedBuffersUsedInResult).toBe(false);
    expect(run.calls()).toBe(4);
    expect(JSON.stringify(result.comparison)).not.toContain(MOVIE_A);
  });

  it("loader_final_header_match compares once after the stamps match", async () => {
    const stableLeft = header(LEFT_ID);
    const stableRight = header(RIGHT_ID);
    const run = scripted([
      { kind: "header", side: "left", status: 200, header: stableLeft },
      { kind: "header", side: "right", status: 200, header: stableRight },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      { kind: "header", side: "left", status: 200, header: stableLeft },
      { kind: "header", side: "right", status: 200, header: stableRight },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
    });
    expect(result.comparison.outcome).toBe("stored_rows_complete");
    expect(result.comparison.reason).toBeNull();
    expect(result.comparison.tallies).toEqual({
      stored_facts_differ: 0,
      observed_only_on_left: 0,
      observed_only_on_right: 0,
      stored_facts_equal: 1,
      duplicate_identity: 0,
    });
    expect(result.comparison.policy_fields_equal).toBe(true);
    expect(result.pureFunctionCalls).toBe(1);
    expect(result.pureInputAttempt).toBe(1);
    expect(result.attemptsStarted).toBe(1);
    expect(result.retriesUsed).toBe(0);
    expect(result.retryLimit).toBe(1);
    expect(result.thirdAttemptStarted).toBe(false);
    expect(result.buffersDiscarded).toEqual([]);
    expect(result.visibleAfterEachAttempt).toEqual([
      {
        outcome: "stored_rows_complete",
        reason: null,
        tallies: result.comparison.tallies,
        bufferKept: true,
      },
    ]);
    expect(result.requestCount).toBeLessThanOrEqual(50);
    expect(run.maxInFlight()).toBeLessThanOrEqual(2);
  });

  it("loader_stamp_mismatch_then_success ignores the first buffer", async () => {
    const changedRight = header(RIGHT_ID, { policy: policy(720) });
    const run = scripted([
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 200, header: header(RIGHT_ID) },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A, "would_encode")],
        total: 1,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A, "would_encode")],
        total: 1,
      },
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 200, header: changedRight },
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 200, header: changedRight },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 200, header: changedRight },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
    });
    expect(result.comparison.outcome).toBe("stored_rows_complete");
    expect(result.comparison.policy_fields_equal).toBe(false);
    expect(result.comparison.policy_field_diffs).toEqual([
      { path: "max_height", left: 1080, right: 720 },
    ]);
    expect(result.comparison.rows[0]?.class).toBe("stored_facts_equal");
    expect(result.comparison.rows[0]?.field_diffs).toEqual([]);
    expect(result.pureFunctionCalls).toBe(1);
    expect(result.pureInputAttempt).toBe(2);
    expect(result.pureInputRightMaxHeight).toBe(720);
    expect(result.attemptsStarted).toBe(2);
    expect(result.retriesUsed).toBe(1);
    expect(result.thirdAttemptStarted).toBe(false);
    expect(result.buffersDiscarded).toEqual([1]);
    expect(result.discardedBuffersUsedInResult).toBe(false);
    expect(
      result.visibleAfterEachAttempt.map((view) => [view.outcome, view.reason, view.bufferKept]),
    ).toEqual([
      ["incomplete", "report_changed_retrying", false],
      ["stored_rows_complete", null, true],
    ]);
    expect(result.visibleAfterEachAttempt[0]?.tallies).toBeNull();
  });

  it("loader_stamp_mismatch_twice does not start a third attempt", async () => {
    const run = scripted([
      { kind: "header", side: "left", status: 200, header: header(LEFT_ID) },
      { kind: "header", side: "right", status: 200, header: header(RIGHT_ID) },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "header",
        side: "left",
        status: 200,
        header: header(LEFT_ID, { finished_at: "2026-10-16T12:05:01Z" }),
      },
      { kind: "header", side: "right", status: 200, header: header(RIGHT_ID) },
      {
        kind: "header",
        side: "left",
        status: 200,
        header: header(LEFT_ID, { finished_at: "2026-10-16T12:05:01Z" }),
      },
      { kind: "header", side: "right", status: 200, header: header(RIGHT_ID) },
      {
        kind: "items",
        side: "left",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "items",
        side: "right",
        offset: 0,
        limit: 200,
        status: 200,
        items: [movie(MOVIE_A)],
        total: 1,
      },
      {
        kind: "header",
        side: "left",
        status: 200,
        header: header(LEFT_ID, { finished_at: "2026-10-16T12:05:02Z" }),
      },
      { kind: "header", side: "right", status: 200, header: header(RIGHT_ID) },
    ]);
    const result = await loadStoredPreviewComparison({
      transport: run.transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: run.controller.signal,
    });
    expect(result.comparison.outcome).toBe("unavailable");
    expect(result.comparison.reason).toBe("report_changed");
    expect(result.comparison.tallies).toBeNull();
    expect(result.pureFunctionCalls).toBe(0);
    expect(result.attemptsStarted).toBe(2);
    expect(result.retriesUsed).toBe(1);
    expect(result.thirdAttemptStarted).toBe(false);
    expect(result.buffersDiscarded).toEqual([1, 2]);
    expect(result.discardedBuffersUsedInResult).toBe(false);
    expect(result.kept).toBeNull();
    expect(run.calls()).toBe(12);
    expect(result.visibleAfterEachAttempt.map((view) => [view.outcome, view.reason])).toEqual([
      ["incomplete", "report_changed_retrying"],
      ["unavailable", "report_changed"],
    ]);
  });

  it("stops when a report total is above 2000 rows", async () => {
    let itemCalls = 0;
    const controller = new AbortController();
    const transport: CompareTransport = {
      async list() {
        throw new Error("list");
      },
      async header({ previewId }) {
        return {
          status: 200,
          data: header(previewId, { processed_count: 2001, counts: counts(2001) }),
        };
      },
      async items({ previewId, offset, limit }) {
        itemCalls += 1;
        return {
          status: 200,
          data: { preview_id: previewId, items: [], total: 2001, offset, limit },
        };
      },
    };
    const result = await loadStoredPreviewComparison({
      transport,
      leftId: LEFT_ID,
      rightId: RIGHT_ID,
      signal: controller.signal,
    });
    expect(result.comparison.outcome).toBe("unavailable");
    expect(result.comparison.reason).toBe("over_budget");
    expect(result.comparison.tallies).toBeNull();
    expect(itemCalls).toBe(1);
    expect(result.pureFunctionCalls).toBe(0);
  });

  it("reads at most two list pages", async () => {
    const calls: number[] = [];
    const controller = new AbortController();
    const transport: CompareTransport = {
      async list({ offset, limit, signal }) {
        if (signal !== controller.signal) throw new Error("list signal was not forwarded");
        calls.push(offset);
        if (calls.length > 2) throw new Error("third list page");
        return {
          status: 200,
          data: {
            items: [header(offset === 0 ? LEFT_ID : RIGHT_ID)],
            total: 41,
            offset,
            limit,
          },
        };
      },
      async header() {
        throw new Error("header");
      },
      async items() {
        throw new Error("items");
      },
    };
    const listed = await loadComparePreviewList(transport, controller.signal);
    expect(calls).toEqual([0, 20]);
    expect(listed.listIncomplete).toBe(true);
    expect(listed.headers).toHaveLength(2);
    expect(listed.error).toBeNull();
  });

  it("does not request a second list page when the total fits in one page", async () => {
    const calls: number[] = [];
    const controller = new AbortController();
    const listed = await loadComparePreviewList(
      {
        async list({ offset, limit }) {
          calls.push(offset);
          return { status: 200, data: { items: [header(LEFT_ID)], total: 1, offset, limit } };
        },
        async header() {
          throw new Error("header");
        },
        async items() {
          throw new Error("items");
        },
      },
      controller.signal,
    );
    expect(calls).toEqual([0]);
    expect(listed.listIncomplete).toBe(false);
    expect(listed.headers).toHaveLength(1);
  });

  it("marks the list incomplete when the second total differs and does not read a third page", async () => {
    const calls: number[] = [];
    const controller = new AbortController();
    const listed = await loadComparePreviewList(
      {
        async list({ offset, limit }) {
          calls.push(offset);
          if (calls.length > 2) throw new Error("third list page");
          return {
            status: 200,
            data: { items: [header(LEFT_ID)], total: offset === 0 ? 25 : 30, offset, limit },
          };
        },
        async header() {
          throw new Error("header");
        },
        async items() {
          throw new Error("items");
        },
      },
      controller.signal,
    );
    expect(calls).toEqual([0, 20]);
    expect(listed.listIncomplete).toBe(true);
  });

  it("returns validation_failed and no headers when a list item is null or malformed", async () => {
    const controller = new AbortController();
    for (const items of [[null], [{ preview_id: null }], [{ name: "missing id" }]]) {
      const calls: string[] = [];
      const listed = await loadComparePreviewList(
        {
          async list({ offset, limit }) {
            calls.push("list");
            return {
              status: 200,
              data: { items, total: 1, offset, limit } as unknown as {
                items: ComparePreviewHeader[];
                total: number;
                offset: number;
                limit: number;
              },
            };
          },
          async header() {
            calls.push("header");
            throw new Error("header");
          },
          async items() {
            calls.push("items");
            throw new Error("items");
          },
        },
        controller.signal,
      );
      expect(calls).toEqual(["list"]);
      expect(listed.headers).toEqual([]);
      expect(listed.listIncomplete).toBe(false);
      expect(listed.error?.outcome).toBe("unavailable");
      expect(listed.error?.reason).toBe("validation_failed");
      expect(listed.error?.tallies).toBeNull();
      expect(listed.error?.rows).toEqual([]);
    }
  });

  it("rejects a string id when header fields the picker reads are malformed", async () => {
    const controller = new AbortController();
    const idOnly = { preview_id: LEFT_ID };
    const badCreatedAt = { ...header(LEFT_ID), created_at: { bad: true } };
    for (const item of [badCreatedAt, idOnly]) {
      const calls: string[] = [];
      const listed = await loadComparePreviewList(
        {
          async list({ offset, limit }) {
            calls.push("list");
            return {
              status: 200,
              data: { items: [item], total: 1, offset, limit } as unknown as {
                items: ComparePreviewHeader[];
                total: number;
                offset: number;
                limit: number;
              },
            };
          },
          async header() {
            calls.push("header");
            throw new Error("header");
          },
          async items() {
            calls.push("items");
            throw new Error("items");
          },
        },
        controller.signal,
      );
      expect(calls).toEqual(["list"]);
      expect(listed.headers).toEqual([]);
      expect(listed.error).not.toBeNull();
      expect(listed.error?.outcome).toBe("unavailable");
      expect(listed.error?.reason).toBe("validation_failed");
      expect(listed.error?.tallies).toBeNull();
    }
  });
});
