import { describe, expect, it } from "vitest";

import {
  activateMirror,
  toggleMirrorEnabled,
  moveMirrorEntry,
  addUserMirror,
  removeMirror,
  normalizeNewMirrorUrl,
  referencedRuleNames,
  definedRuleNames,
  selectableRuleNames,
  isOrphanedRule,
  indexerSearchMatch,
  renameRuleInRulesets,
  siteHealthGroup,
  siteOrigin,
  duplicateSources,
  siteRateLimit,
  mirrorFailureMark,
  siteMirrors,
  sitePriority,
  siteTestFacetValue,
  siteTypeLabel,
} from "@/lib/indexers";
import type { MirrorEntry, Site } from "@/lib/indexers";

function site(over: Partial<Site> = {}): Site {
  return {
    id: "s1",
    name: "Example Tracker",
    url: "https://tracker.example.com",
    supports_tv: true,
    supports_movies: true,
    site_type: "torznab",
    enabled: true,
    ...over,
  };
}

describe("siteTypeLabel", () => {
  it("labels native and torznab types", () => {
    expect(siteTypeLabel.native).toBe("System");
    expect(siteTypeLabel.torznab).toBe("Custom");
  });
});

describe("indexerSearchMatch", () => {
  it("matches on name or url, case-insensitively", () => {
    expect(indexerSearchMatch(site(), "example")).toBe(true);
    expect(indexerSearchMatch(site({ name: "Foo" }), "tracker.example")).toBe(true);
    expect(indexerSearchMatch(site({ name: "Foo", url: "https://x" }), "example")).toBe(false);
  });
});

describe("siteTestFacetValue", () => {
  it("buckets error vs everything else as ok", () => {
    expect(siteTestFacetValue(site({ last_test_status: "error" }))).toBe("error");
    expect(siteTestFacetValue(site({ last_test_status: "ok" }))).toBe("ok");
    expect(siteTestFacetValue(site({ last_test_status: null }))).toBe("ok");
  });
});

describe("siteHealthGroup", () => {
  it("prioritizes failed, then healthy, then untested", () => {
    expect(siteHealthGroup(site({ last_test_status: "error" })).key).toBe("failed");
    expect(
      siteHealthGroup(site({ last_test_status: "ok", last_success_at: "2026-01-01" })).key,
    ).toBe("healthy");
    expect(siteHealthGroup(site()).key).toBe("untested");
  });

  it("orders failed < healthy < untested", () => {
    const failed = siteHealthGroup(site({ last_test_status: "error" })).sortOrder;
    const healthy = siteHealthGroup(site({ last_success_at: "2026-01-01" })).sortOrder;
    const untested = siteHealthGroup(site()).sortOrder;
    expect(failed).toBeLessThan(healthy);
    expect(healthy).toBeLessThan(untested);
  });
});

describe("sitePriority", () => {
  it("defaults unset priority to 100", () => {
    expect(sitePriority(site())).toBe(100);
    expect(sitePriority(site({ priority: 5 }))).toBe(5);
    expect(sitePriority(site({ priority: null }))).toBe(100);
  });
});

describe("siteMirrors", () => {
  it("returns the structured mirror list when present", () => {
    const mirrors = [
      { url: "https://a", enabled: true, source: "seeded" as const },
      { url: "https://b", enabled: false, source: "user" as const },
    ];
    expect(siteMirrors(site({ mirrors }))).toEqual(mirrors);
  });

  it("backfills from available_urls as deletable user mirrors", () => {
    const result = siteMirrors(site({ mirrors: [], available_urls: ["https://a", "https://b"] }));
    expect(result).toEqual([
      { url: "https://a", enabled: true, source: "user" },
      { url: "https://b", enabled: true, source: "user" },
    ]);
  });
});

describe("renameRuleInRulesets", () => {
  it("renames references in every ruleset without changing the input", () => {
    const rulesets = [
      { name: "TV", rule_names: ["old", "other"], libraries: ["ALL_TV"] },
      { name: "Movies", rule_names: ["old"], libraries: ["ALL_MOVIES"] },
    ];
    expect(renameRuleInRulesets(rulesets, "old", "new")).toEqual([
      { ...rulesets[0], rule_names: ["new", "other"] },
      { ...rulesets[1], rule_names: ["new"] },
    ]);
    expect(rulesets[0].rule_names).toEqual(["old", "other"]);
    expect(rulesets[1].rule_names).toEqual(["old"]);
  });

  it("keeps unrelated rulesets unchanged by identity", () => {
    const untouched = { rule_names: ["other"] };
    expect(renameRuleInRulesets([untouched], "old", "new")[0]).toBe(untouched);
  });

  it("does not capture empty references when naming a new rule", () => {
    const ruleset = { rule_names: [""] };
    expect(renameRuleInRulesets([ruleset], "", "new")[0]).toBe(ruleset);
  });

  it("keeps the same name unchanged", () => {
    const ruleset = { rule_names: ["old"] };
    expect(renameRuleInRulesets([ruleset], "old", "old")[0]).toBe(ruleset);
  });

  it("accepts null and missing rule names", () => {
    const rulesets = [{ rule_names: null }, {}];
    const result = renameRuleInRulesets(rulesets, "old", "new");
    expect(result[0]).toBe(rulesets[0]);
    expect(result[1]).toBe(rulesets[1]);
  });

  it("replaces every matching reference when the name is cleared", () => {
    expect(renameRuleInRulesets([{ rule_names: ["old", "old"] }], "old", "")).toEqual([
      { rule_names: ["", ""] },
    ]);
  });
});

const m = (url: string, over: Partial<MirrorEntry> = {}): MirrorEntry => ({
  url,
  enabled: true,
  source: "user",
  ...over,
});

describe("activateMirror", () => {
  it("enables a disabled target without changing other mirrors or the input", () => {
    const mirrors = [m("a", { enabled: false }), m("b")];
    const result = activateMirror(mirrors, "a");
    expect(result).toEqual([m("a"), mirrors[1]]);
    expect(result[1]).toBe(mirrors[1]);
    expect(mirrors[0].enabled).toBe(false);
  });
});

describe("toggleMirrorEnabled", () => {
  it.each([true, false])("flips a non-active mirror from %s", (enabled) => {
    const mirrors = [m("a"), m("b", { enabled, source: "seeded" })];
    expect(toggleMirrorEnabled(mirrors, "a", "b")).toEqual({
      ok: true,
      mirrors: [m("a"), m("b", { enabled: !enabled, source: "seeded" })],
    });
    expect(mirrors[1].enabled).toBe(enabled);
  });
  it("requires active present and enabled", () => {
    const mirrors = [m("a")];
    expect(toggleMirrorEnabled(mirrors, "a", "a")).toEqual({
      ok: false,
      error: "Can't disable the active mirror — switch active first",
    });
    expect(mirrors).toEqual([m("a")]);
  });
});

describe("moveMirrorEntry", () => {
  it("reorders seeded and user mirrors without changing the input", () => {
    const mirrors = [m("a", { source: "seeded" }), m("b")];
    expect(moveMirrorEntry(mirrors, 0, 1)).toEqual([mirrors[1], mirrors[0]]);
    expect(moveMirrorEntry(mirrors, 1, -1)).toEqual([mirrors[1], mirrors[0]]);
    expect(mirrors.map((entry) => entry.url)).toEqual(["a", "b"]);
  });
  it.each([
    [0, -1],
    [1, 1],
    [-1, 1],
    [2, -1],
  ] as const)("keeps the same array for out-of-range move %s %s", (index, dir) => {
    const mirrors = [m("a"), m("b")];
    expect(moveMirrorEntry(mirrors, index, dir)).toBe(mirrors);
  });
});

describe("addUserMirror", () => {
  it("trims and appends an enabled user mirror without changing the input", () => {
    const mirrors = [m("a")];
    expect(addUserMirror(mirrors, " b ")).toEqual({ ok: true, mirrors: [m("a"), m("b")] });
    expect(mirrors).toEqual([m("a")]);
  });
  it("rejects an exact duplicate", () => {
    expect(addUserMirror([m("a")], " a ")).toEqual({ ok: false, error: "URL already exists" });
  });
  it("ignores whitespace-only input", () => {
    expect(addUserMirror([], "  ")).toEqual({ ok: false, error: "" });
  });
  it("rejects a normalized native duplicate", () => {
    expect(addUserMirror([m("https://x.org")], "https://X.org/", { originOnly: true })).toEqual({
      ok: false,
      error: "URL already exists",
    });
  });
  it("keeps a custom Torznab HTTP path unchanged", () => {
    expect(addUserMirror([], "http://prowlarr:9696/1/api")).toEqual({
      ok: true,
      mirrors: [m("http://prowlarr:9696/1/api")],
    });
  });
  it("rejects invalid native input without changing the list", () => {
    const mirrors = [m("https://x.org")];
    expect(addUserMirror(mirrors, "http://x.org", { originOnly: true }).ok).toBe(false);
    expect(mirrors).toEqual([m("https://x.org")]);
  });
  it("appends the normalized native origin", () => {
    expect(addUserMirror([], " https://X.org/ ", { originOnly: true })).toEqual({
      ok: true,
      mirrors: [m("https://x.org")],
    });
  });
});

describe("removeMirror", () => {
  it("allows deleting user mirror without changing the input", () => {
    const mirrors = [m("a"), m("b")];
    expect(removeMirror(mirrors, "a", "b")).toEqual({ ok: true, mirrors: [m("a")] });
    expect(mirrors).toHaveLength(2);
  });
  it("rejects deleting seeded", () => {
    expect(removeMirror([m("a", { source: "seeded" })], "b", "a")).toEqual({
      ok: false,
      error: "Built-in mirrors can't be deleted — disable it instead",
    });
  });
  it("refuses removing the active user mirror", () => {
    expect(removeMirror([m("a")], "a", "a")).toEqual({
      ok: false,
      error: "Can't remove the active mirror",
    });
  });
  it("keeps the active mirror present and enabled after successful edits", () => {
    const activated = activateMirror([m("a"), m("b", { enabled: false }), m("c")], "b");
    const toggled = toggleMirrorEnabled(activated, "b", "a");
    expect(toggled.ok).toBe(true);
    if (!toggled.ok) throw new Error(toggled.error);
    const removed = removeMirror(toggled.mirrors, "b", "c");
    expect(removed.ok).toBe(true);
    if (!removed.ok) throw new Error(removed.error);
    expect(removed.mirrors.find((entry) => entry.url === "b")?.enabled).toBe(true);
  });
});

describe("normalizeNewMirrorUrl", () => {
  it.each([
    "http://x.org",
    "https://x.org/path",
    "https://x.org?a=1",
    "https://x.org#fragment",
    "not a url",
  ])("rejects invalid origin %s", (url) => {
    expect(normalizeNewMirrorUrl(url).ok).toBe(false);
  });
  it("rejects credentials without exposing the password", () => {
    const result = normalizeNewMirrorUrl("https://user:pw@x.org");
    expect(result).toEqual({ ok: false, error: "Mirror URL must not contain credentials" });
    expect(JSON.stringify(result)).not.toContain("pw");
  });
  it("normalizes host case and trailing slash", () => {
    expect(normalizeNewMirrorUrl(" https://X.org/ ")).toEqual({ ok: true, url: "https://x.org" });
  });
  it("keeps a non-default port", () => {
    expect(normalizeNewMirrorUrl("https://x.org:8443")).toEqual({
      ok: true,
      url: "https://x.org:8443",
    });
  });
});

describe("referencedRuleNames", () => {
  it("unions exact references across rulesets", () => {
    expect([
      ...referencedRuleNames([{ rule_names: ["a", "b"] }, { rule_names: ["b", "c"] }]),
    ]).toEqual(["a", "b", "c"]);
  });
  it("accepts missing and null references", () => {
    expect([...referencedRuleNames([{}, { rule_names: null }])]).toEqual([]);
  });
  it("accepts no rulesets", () => {
    expect(referencedRuleNames([]).size).toBe(0);
  });
});
describe("definedRuleNames", () => {
  it("keeps title then flag order and duplicate names", () => {
    expect(definedRuleNames([{ name: "a" }, { name: "a" }], [{ name: "b" }])).toEqual([
      "a",
      "a",
      "b",
    ]);
  });
  it("drops blank, missing and null names", () => {
    expect(definedRuleNames([{ name: "" }, {}, { name: null }, { name: "a" }])).toEqual(["a"]);
  });
  it("accepts null and undefined lists", () => {
    expect(definedRuleNames(null, undefined)).toEqual([]);
  });
});
describe("selectableRuleNames", () => {
  it("includes unreferenced definitions then stale references with duplicates removed", () => {
    const defined = ["a", "a", "unreferenced"];
    const ruleset = { rule_names: ["a", "deleted", "deleted"] };
    expect(selectableRuleNames(defined, ruleset)).toEqual(["a", "unreferenced", "deleted"]);
    expect(defined).toEqual(["a", "a", "unreferenced"]);
    expect(ruleset.rule_names).toEqual(["a", "deleted", "deleted"]);
  });
  it("returns no choices when nothing is defined or referenced", () => {
    expect(selectableRuleNames([], {})).toEqual([]);
    expect(selectableRuleNames([], { rule_names: null })).toEqual([]);
  });
});
describe("isOrphanedRule", () => {
  it("warns for a named unreferenced rule", () => {
    expect(isOrphanedRule({ name: "a" }, new Set())).toBe(true);
  });
  it("does not warn for a referenced rule", () => {
    expect(isOrphanedRule({ name: "a" }, new Set(["a"]))).toBe(false);
  });
  it.each([{}, { name: "" }, { name: null }])("does not warn for an unnamed rule %j", (rule) => {
    expect(isOrphanedRule(rule, new Set())).toBe(false);
  });
  it("matches case exactly", () => {
    // backend compares names with == (miramedia/indexers/utils.py)
    expect(isOrphanedRule({ name: "HDR" }, referencedRuleNames([{ rule_names: ["hdr"] }]))).toBe(
      true,
    );
  });
  it("does not trim whitespace", () => {
    expect(isOrphanedRule({ name: "x " }, referencedRuleNames([{ rule_names: ["x"] }]))).toBe(true);
    expect(definedRuleNames([{ name: " " }])).toEqual([" "]);
    expect(selectableRuleNames(["x "], { rule_names: ["x"] })).toEqual(["x ", "x"]);
  });
});

describe("mirrorFailureMark", () => {
  const health = {
    url: "https://a.example",
    consecutive_failures: 0,
    demoted: false,
    last_success_at: null,
    last_failure_at: null,
  };

  it("marks only a mirror that fails", () => {
    expect(mirrorFailureMark(undefined)).toBeNull();
    expect(mirrorFailureMark(health)).toBeNull();
    expect(mirrorFailureMark({ ...health, consecutive_failures: 1 })).toEqual({
      status: "warning",
      label: "Failing ×1",
    });
    expect(mirrorFailureMark({ ...health, consecutive_failures: 4, demoted: true })).toEqual({
      status: "failed",
      label: "Failing ×4",
    });
  });
});

describe("site diagnostics", () => {
  it("removes credentials and private paths before display or search", () => {
    const privateSite = site({
      url: "https://user:secret@example.test:7443/private/api?key=secret",
    });
    expect(siteOrigin(privateSite.url)).toBe("https://example.test:7443");
    expect(indexerSearchMatch(privateSite, "secret")).toBe(false);
    expect(siteOrigin("javascript:alert(1)")).toBe("");
  });

  it("reports a matching custom origin without modifying its settings", () => {
    const builtIn = site({ id: "s2", site_type: "native", url: "https://example.test" });
    const custom = site({ url: "https://example.test:443/private/torznab" });
    expect(duplicateSources([builtIn, custom])).toEqual([custom.name]);
    expect(duplicateSources([builtIn, site({ url: "https://example.test.evil" })])).toEqual([]);
  });

  it("checks feed limits before manual tests and prefers a fresh valid empty search", () => {
    const result = site({
      last_test_status: "error",
      health: [
        {
          operation: "search",
          consecutive_failures: 0,
          last_reason: "empty",
          last_valid_at: "2026-01-01T10:30:00Z",
          last_empty_at: "2026-01-01T10:30:00Z",
          next_allowed_at: null,
          rate_limited_until: null,
          last_test_success_at: null,
          first_failure_at: null,
          previous_reason: null,
          recovered_at: null,
          mismatch_count: 0,
          report: null,
          baseline: null,
          review_id: null,
        },
      ],
    });
    expect(siteHealthGroup(result).key).toBe("healthy");
    result.health!.push({
      ...result.health![0],
      operation: "latest",
      rate_limited_until: "2026-01-01T11:00:00Z",
    });
    expect(siteRateLimit(result)).toBe(Date.parse("2026-01-01T11:00:00Z"));
  });
});
