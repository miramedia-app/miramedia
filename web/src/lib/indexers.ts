import type { MirrorHealthRead, SiteHealthRead } from "@/lib/api/gen/models";

export type MirrorSource = "seeded" | "user";

export type MirrorEntry = {
  url: string;
  enabled: boolean;
  source: MirrorSource;
};

export type Site = {
  id: string;
  name: string;
  url: string;
  available_urls?: string[];
  mirrors?: MirrorEntry[];
  api_key?: string | null;
  supports_tv: boolean;
  supports_movies: boolean;
  cloudflare_protected?: boolean;
  site_type: string;
  enabled: boolean;
  is_preloaded?: boolean;
  priority?: number | null;
  last_test_status?: string | null;
  last_test_at?: string | null;
  last_success_at?: string | null;
  health?: SiteHealthRead[];
};

export const siteTypeLabel: Record<string, string> = {
  native: "System",
  torznab: "Custom",
};

/** Keep private paths, API keys and URL credentials out of the list. */
export function siteOrigin(value: string): string {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.origin : "";
  } catch {
    return "";
  }
}

export function duplicateSources(sites: Site[]): string[] {
  const origins = (site: Site) =>
    [site.url, ...(site.available_urls ?? [])].map(siteOrigin).filter(Boolean);
  const builtIn = new Set(sites.filter((s) => s.site_type === "native").flatMap(origins));
  return sites
    .filter((s) => s.site_type === "torznab" && origins(s).some((o) => builtIn.has(o)))
    .map((site) => site.name);
}

/** An explicit provider delay blocks manual checks for both operations. */
export function siteRateLimit(site: Site): number {
  return Math.max(
    0,
    ...(site.health ?? []).map((row) => Date.parse(row.rate_limited_until ?? "") || 0),
  );
}

/** Free-text search predicate for an indexer site row. */
export function indexerSearchMatch(s: Site, q: string): boolean {
  return s.name.toLowerCase().includes(q) || siteOrigin(s.url).toLowerCase().includes(q);
}

/** Facet bucket for a site's last test outcome. */
export function siteTestFacetValue(s: Site): "error" | "ok" {
  return s.last_test_status === "error" ? "error" : "ok";
}

export interface HealthGroup {
  key: string;
  label: string;
  sortOrder: number;
}

/** Health grouping bucket: failed → healthy → untested. */
export function siteHealthGroup(s: Site): HealthGroup {
  const current = s.health?.find((row) => row.operation === "search" && row.last_reason);
  if (
    siteRateLimit(s) > Date.now() ||
    s.health?.some((row) => row.consecutive_failures > 0 || row.review_id) ||
    (!current && s.last_test_status === "error")
  ) {
    return { key: "failed", label: "Failed", sortOrder: 0 };
  }
  if (current?.last_valid_at || s.last_test_status === "ok")
    return { key: "healthy", label: "Healthy", sortOrder: 1 };
  if (s.last_success_at) return { key: "healthy", label: "Healthy", sortOrder: 1 };
  return { key: "untested", label: "Untested", sortOrder: 2 };
}

/** Effective priority (default 100 when unset). Lower is searched first. */
export function sitePriority(s: Site): number {
  return s.priority ?? 100;
}

/**
 * A site's structured mirror list. Backfills from the legacy flat
 * `available_urls` for any row/response that predates the `mirrors` field, so
 * the UI always has something to render (treated as deletable user mirrors).
 */
export function siteMirrors(s: Site): MirrorEntry[] {
  if (s.mirrors && s.mirrors.length > 0) return s.mirrors;
  return (s.available_urls ?? []).map((url) => ({
    url,
    enabled: true,
    source: "user" as const,
  }));
}

/** Mark of a mirror whose last searches failed, or null when there is nothing to report. */
export function mirrorFailureMark(
  health: MirrorHealthRead | undefined,
): { status: "failed" | "warning"; label: string } | null {
  if (!health || health.consecutive_failures === 0) return null;
  return {
    status: health.demoted ? "failed" : "warning",
    label: `Failing ×${health.consecutive_failures}`,
  };
}

/** Carry a rule rename into every ruleset that referenced the old name. */
export function renameRuleInRulesets<T extends { rule_names?: string[] | null }>(
  rulesets: readonly T[],
  oldName: string,
  newName: string,
): T[] {
  if (!oldName || oldName === newName) return [...rulesets];
  return rulesets.map((rs) =>
    rs.rule_names?.includes(oldName)
      ? { ...rs, rule_names: rs.rule_names.map((n) => (n === oldName ? newName : n)) }
      : rs,
  );
}

export type MirrorEdit = { ok: true; mirrors: MirrorEntry[] } | { ok: false; error: string };

/** Selecting the active mirror also enables it — the active URL cannot be off. */
export function activateMirror(mirrors: readonly MirrorEntry[], url: string): MirrorEntry[] {
  return mirrors.map((m) => (m.url === url ? { ...m, enabled: true } : m));
}

export function toggleMirrorEnabled(
  mirrors: readonly MirrorEntry[],
  activeUrl: string,
  url: string,
): MirrorEdit {
  if (url === activeUrl) {
    return { ok: false, error: "Can't disable the active mirror — switch active first" };
  }
  return {
    ok: true,
    mirrors: mirrors.map((m) => (m.url === url ? { ...m, enabled: !m.enabled } : m)),
  };
}

/** Swap with the neighbour; returns the SAME array when the move is out of range. */
export function moveMirrorEntry(mirrors: MirrorEntry[], index: number, dir: -1 | 1): MirrorEntry[] {
  const next = index + dir;
  if (index < 0 || index >= mirrors.length || next < 0 || next >= mirrors.length) return mirrors;
  const copy = [...mirrors];
  [copy[index], copy[next]] = [copy[next], copy[index]];
  return copy;
}

export function addUserMirror(
  mirrors: readonly MirrorEntry[],
  rawUrl: string,
  opts: { originOnly?: boolean } = {},
): MirrorEdit {
  let trimmed = rawUrl.trim();
  if (!trimmed) return { ok: false, error: "" };
  if (opts.originOnly) {
    const normalized = normalizeNewMirrorUrl(trimmed);
    if (!normalized.ok) return normalized;
    trimmed = normalized.url;
  }
  if (mirrors.some((m) => m.url === trimmed)) return { ok: false, error: "URL already exists" };
  return { ok: true, mirrors: [...mirrors, { url: trimmed, enabled: true, source: "user" }] };
}

export function removeMirror(
  mirrors: readonly MirrorEntry[],
  activeUrl: string,
  url: string,
): MirrorEdit {
  if (url === activeUrl) return { ok: false, error: "Can't remove the active mirror" };
  if (mirrors.find((m) => m.url === url)?.source === "seeded") {
    return { ok: false, error: "Built-in mirrors can't be deleted — disable it instead" };
  }
  return { ok: true, mirrors: mirrors.filter((m) => m.url !== url) };
}

/** UX pre-check for a NEW built-in-site mirror. The server stays authoritative. */
export function normalizeNewMirrorUrl(
  raw: string,
): { ok: true; url: string } | { ok: false; error: string } {
  let u: URL;
  try {
    u = new URL(raw.trim());
  } catch {
    return { ok: false, error: "Enter a full address such as https://example.org" };
  }
  if (u.protocol !== "https:") return { ok: false, error: "Mirror URL must start with https://" };
  if (u.username || u.password) {
    return { ok: false, error: "Mirror URL must not contain credentials" };
  }
  if (u.pathname !== "/" || u.search || u.hash) {
    return { ok: false, error: "Mirror URL must be a site address with no path or query" };
  }
  return { ok: true, url: u.origin };
}

type NamedRule = { name?: string | null };
type RuleRefs = { rule_names?: readonly string[] | null };

/** Every rule name that at least one ruleset lists. Exact, case-sensitive — same as the backend. */
export function referencedRuleNames(rulesets: readonly RuleRefs[]): Set<string> {
  return new Set(rulesets.flatMap((rs) => rs.rule_names ?? []));
}

/** Non-empty names of all defined rules, in list order (duplicates kept). */
export function definedRuleNames(
  ...ruleLists: (readonly NamedRule[] | null | undefined)[]
): string[] {
  return ruleLists
    .flatMap((list) => list ?? [])
    .map((r) => r.name ?? "")
    .filter(Boolean);
}

/**
 * Names a ruleset can toggle: defined rules first, then stale references
 * (rule deleted, ruleset still lists it) so they stay visible and removable.
 */
export function selectableRuleNames(defined: readonly string[], ruleset: RuleRefs): string[] {
  return [...new Set([...defined, ...(ruleset.rule_names ?? [])])];
}

/** A named rule that no ruleset lists has no effect on searches. */
export function isOrphanedRule(rule: NamedRule, referenced: ReadonlySet<string>): boolean {
  return !!rule.name && !referenced.has(rule.name);
}
