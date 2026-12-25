import { describe, expect, it } from "vitest";

import { latestRuns, proposalResult, runSummary } from "./viewing-sync-results";
import { mappableUsers } from "./viewing-sync-tab";

describe("mappableUsers", () => {
  it("joins the server users with the stored map", () => {
    const map = { "AA-BB": "user-1", gone: "user-2", removed: "" };
    const users = [
      { id: "aabb", name: "Ada" },
      { id: "ccdd", name: "Carl" },
    ];
    // The stored key stays, so a change does not add a second entry.
    expect(mappableUsers(map, users)).toEqual([
      { id: "AA-BB", name: "Ada" },
      { id: "ccdd", name: "Carl" },
      { id: "gone", name: null },
    ]);
  });
});

describe("results", () => {
  it("tells a proposal from a write", () => {
    expect(proposalResult({ action: "upsert_progress", applied_at: null })).toBe("Proposal only");
    expect(proposalResult({ action: "upsert_progress", applied_at: "2026-01-01" })).toBe("Written");
    expect(proposalResult({ action: "skip_manual", applied_at: null })).toBe("Nothing to do");
  });

  it("reads old runs without the new counters", () => {
    const run = {
      id: "1",
      connector: "emby",
      started_at: "",
      finished_at: null,
      status: "success",
      metrics: { users_seen: 1, users_mapped: 2, proposed_watched_sets: 3 },
      error_redacted: null,
    };
    expect(runSummary(run)).toContain("1 of 2 users read");
    expect(runSummary(run)).toMatch(/3 changes proposed · 0 written$/);
    const pushed = { ...run, id: "2", metrics: { pushed: 4 } };
    expect(runSummary(pushed)).toMatch(/4 sent to Emby$/);
    expect(latestRuns([pushed, { ...run, connector: "trakt" }, run]).map((r) => r.id)).toEqual([
      "2",
      "1",
    ]);
  });
});
