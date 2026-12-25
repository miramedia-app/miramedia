"use client";

import * as React from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { apiErrorDetail, validationErrorText } from "@/lib/api/error-detail";
import { ApiError } from "@/lib/api/fetch";
import {
  clearOverridePath,
  exportSettings as exportSettingsApi,
  getSystemSettings,
  importSettings as importSettingsApi,
  resetSystemSettings,
  updateSystemSettings,
} from "@/lib/api/gen/endpoints/system/system";
import { qk } from "@/lib/query-keys";
import type { SystemSettingsUpdate } from "@/lib/api/gen/models";
type SettingsUpdate = SystemSettingsUpdate;
import type { AnyObj, SetPath } from "./_shared";
import { getAt, newRowKey } from "./_shared";

const MISC_TABS = ["general", "libraries", "torrents", "indexers", "imports"] as const;
type MiscTab = (typeof MISC_TABS)[number];
/** The tab of each `[misc]` key that is not on General. */
const MISC_KEY_TABS: Record<string, MiscTab> = {
  show_directory: "libraries",
  movie_directory: "libraries",
  show_libraries: "libraries",
  movie_libraries: "libraries",
  naming: "libraries",
  auto_download_interval_hours: "torrents",
  cleanup_after_import: "torrents",
  completed_torrent_path: "torrents",
  continuous_download: "torrents",
  download_specials: "torrents",
  import_sweep_interval_minutes: "torrents",
  incomplete_torrent_path: "torrents",
  integrity_check_enabled: "torrents",
  integrity_check_interval_hours: "torrents",
  quality_upgrades: "torrents",
  episode_quality_upgrades: "torrents",
  quality_upgrades_codec_hdr: "torrents",
  replace_lost_files: "torrents",
  upgrade_until_quality: "torrents",
  indexer_query_result_retention_days: "indexers",
  release_feeds_enabled: "indexers",
  release_feeds_maxage_days: "indexers",
  release_feeds_poll_interval_minutes: "indexers",
  release_feeds_start_downloads: "indexers",
  auto_pick_confidence_threshold: "imports",
};
export function settingsTabForPath([section, key]: string[]): string {
  if (section === "misc") return MISC_KEY_TABS[key ?? ""] ?? "general";
  if (section === "prune") return "libraries";
  if (section === "encode") return "encodes";
  if (section === "streams") return "playback";
  if (section === "indexers" && INDEXER_SCORING_KEYS.has(key ?? "")) return "scores";
  return section ?? "general";
}
export function splitMisc(obj: AnyObj | undefined, want: MiscTab): AnyObj {
  return Object.fromEntries(
    Object.entries(obj ?? {}).filter(([key]) => settingsTabForPath(["misc", key]) === want),
  );
}
/** Keep unsaved sibling-tab edits when a server reset changes another slice. */
export function reconcileMisc(local: AnyObj, previous: AnyObj | undefined, next: AnyObj): AnyObj {
  if (!previous) return initMiscFromServer(next);
  const initialized = initMiscFromServer(next);
  return Object.assign(
    {},
    ...MISC_TABS.map((tab) =>
      isSectionDirty(splitMisc(local, tab), splitMisc(previous, tab))
        ? splitMisc(local, tab)
        : splitMisc(initialized, tab),
    ),
  );
}

export const INDEXER_SCORING_KEYS = new Set<string>([
  "quality_options",
  "codec_options",
  "title_scoring_rules",
  "indexer_flag_scoring_rules",
  "scoring_rule_sets",
  "minimum_seeders",
  "maximum_seeders",
  "min_size_mb",
  "max_size_mb",
  "preferred_languages",
  "rejected_languages",
  "recency_bonus",
  "recency_decay_days",
]);

/** Reorderable/deletable list keys that carry a synthetic `_key` in local state. */
export const INDEXER_KEYED_LISTS = [
  "quality_options",
  "codec_options",
  "title_scoring_rules",
  "indexer_flag_scoring_rules",
] as const;

export const MISC_KEYED_LISTS = ["show_libraries", "movie_libraries"] as const;

export type SettingsEditorSections = {
  misc: AnyObj;
  auth: AnyObj;
  notifications: AnyObj;
  torrents: AnyObj;
  indexers: AnyObj;
  metadata: AnyObj;
  requests: AnyObj;
  subtitles: AnyObj;
  imports: AnyObj;
  updates: AnyObj;
  cloudflare: AnyObj;
  watchlists: AnyObj;
  streams: AnyObj;
  playback: AnyObj;
  prune: AnyObj;
  encode: AnyObj;
  viewing_sync: AnyObj;
};
type SectionName = keyof SettingsEditorSections;

export type SettingsSnapshot = Partial<SettingsEditorSections> & {
  overrides?: AnyObj;
  defaults?: AnyObj;
  revision?: number | null;
};

export type ImportMode = "replace" | "merge";

export function splitIndexer(obj: AnyObj | undefined, want: "providers" | "scoring"): AnyObj {
  const out: AnyObj = {};
  if (!obj) return out;
  for (const [k, v] of Object.entries(obj)) {
    const isScoring = INDEXER_SCORING_KEYS.has(k);
    if ((want === "scoring" && isScoring) || (want === "providers" && !isScoring)) {
      out[k] = v;
    }
  }
  return out;
}

export function stableStringify(value: unknown): string {
  if (value === null || value === undefined) return JSON.stringify(value ?? null);
  if (typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(stableStringify).join(",") + "]";
  const obj = value as AnyObj;
  // `_key` is a client-only synthetic id (stable React keys); it never leaves
  // the browser, so ignore it here or dirty detection would trip permanently.
  const keys = Object.keys(obj)
    .filter((k) => k !== "_key")
    .sort();
  return "{" + keys.map((k) => JSON.stringify(k) + ":" + stableStringify(obj[k])).join(",") + "}";
}

/** Attach a stable synthetic `_key` to each object row of a list. */
export function keyRows(list: unknown): unknown {
  if (!Array.isArray(list)) return list;
  return list.map((row) =>
    row && typeof row === "object" && !Array.isArray(row)
      ? { ...(row as AnyObj), _key: (row as AnyObj)._key ?? newRowKey() }
      : row,
  );
}

/** Deep-remove every `_key` before submitting to the API. */
export function stripRowKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(stripRowKeys);
  if (value && typeof value === "object") {
    const out: AnyObj = {};
    for (const [k, v] of Object.entries(value as AnyObj)) {
      if (k === "_key") continue;
      out[k] = stripRowKeys(v);
    }
    return out;
  }
  return value;
}

export function initMiscFromServer(misc: AnyObj): AnyObj {
  const next = structuredClone(misc) as AnyObj;
  if (!next.naming) next.naming = {};
  for (const k of MISC_KEYED_LISTS) {
    if (Array.isArray(next[k])) next[k] = keyRows(next[k]);
  }
  return next;
}

export function initIndexersFromServer(indexers: AnyObj): AnyObj {
  const next = structuredClone(indexers) as AnyObj;
  for (const k of INDEXER_KEYED_LISTS) {
    if (Array.isArray(next[k])) next[k] = keyRows(next[k]);
  }
  return next;
}

export function isSectionDirty(cur: unknown, orig: unknown): boolean {
  return orig !== undefined && stableStringify(cur) !== stableStringify(orig);
}

export function computeDirtyTabs(
  loaded: boolean,
  local: SettingsEditorSections,
  server: Partial<SettingsEditorSections>,
): Set<string> {
  const dirty = new Set<string>();
  if (!loaded) return dirty;

  for (const tab of MISC_TABS)
    if (isSectionDirty(splitMisc(local.misc, tab), splitMisc(server.misc, tab))) dirty.add(tab);
  if (isSectionDirty(local.cloudflare, server.cloudflare)) dirty.add("general");
  if (isSectionDirty(local.prune, server.prune)) dirty.add("libraries");
  if (isSectionDirty(local.encode, server.encode)) dirty.add("encodes");
  if (isSectionDirty(local.viewing_sync, server.viewing_sync)) dirty.add("viewing_sync");
  if (isSectionDirty(local.torrents, server.torrents)) dirty.add("torrents");
  if (
    isSectionDirty(
      splitIndexer(local.indexers, "providers"),
      splitIndexer(server.indexers, "providers"),
    )
  ) {
    dirty.add("indexers");
  }
  if (
    isSectionDirty(
      splitIndexer(local.indexers, "scoring"),
      splitIndexer(server.indexers, "scoring"),
    )
  ) {
    dirty.add("scores");
  }
  if (isSectionDirty(local.notifications, server.notifications)) dirty.add("notifications");
  if (isSectionDirty(local.metadata, server.metadata)) dirty.add("metadata");
  if (isSectionDirty(local.requests, server.requests)) dirty.add("requests");
  if (isSectionDirty(local.watchlists, server.watchlists)) dirty.add("watchlists");
  if (
    isSectionDirty(local.streams, server.streams) ||
    isSectionDirty(local.playback, server.playback)
  ) {
    dirty.add("playback");
  }
  if (isSectionDirty(local.subtitles, server.subtitles)) dirty.add("subtitles");
  if (isSectionDirty(local.imports, server.imports)) dirty.add("imports");
  if (isSectionDirty(local.updates, server.updates)) dirty.add("updates");
  if (isSectionDirty(local.auth, server.auth)) dirty.add("auth");
  return dirty;
}

/**
 * Build the PUT body from dirty tabs only.
 *
 * The API merges partial patches, so unchanged tabs stay out of the payload.
 */
export function composeSavePayload(
  local: SettingsEditorSections,
  dirtyTabs: ReadonlySet<string>,
): SettingsUpdate {
  const payload: SettingsUpdate = {};
  if (dirtyTabs.has("general")) {
    payload.cloudflare = local.cloudflare;
  }
  const miscSlices = MISC_TABS.filter((tab) => dirtyTabs.has(tab));
  if (miscSlices.length)
    payload.misc = stripRowKeys(
      Object.assign({}, ...miscSlices.map((tab) => splitMisc(local.misc, tab))),
    ) as SettingsUpdate["misc"];
  if (dirtyTabs.has("libraries")) payload.prune = local.prune;
  if (dirtyTabs.has("encodes")) payload.encode = local.encode;
  if (dirtyTabs.has("viewing_sync")) payload.viewing_sync = local.viewing_sync;
  if (dirtyTabs.has("auth")) payload.auth = local.auth;
  if (dirtyTabs.has("notifications")) payload.notifications = local.notifications;
  if (dirtyTabs.has("torrents")) payload.torrents = local.torrents;
  if (dirtyTabs.has("indexers") || dirtyTabs.has("scores")) {
    payload.indexers = stripRowKeys(local.indexers) as SettingsUpdate["indexers"];
  }
  if (dirtyTabs.has("metadata")) payload.metadata = local.metadata;
  if (dirtyTabs.has("requests")) payload.requests = local.requests;
  if (dirtyTabs.has("watchlists")) payload.watchlists = local.watchlists;
  if (dirtyTabs.has("playback")) {
    payload.streams = local.streams;
    payload.playback = local.playback;
  }
  if (dirtyTabs.has("subtitles")) payload.subtitles = local.subtitles;
  if (dirtyTabs.has("imports")) payload.imports = local.imports;
  if (dirtyTabs.has("updates")) payload.updates = local.updates;
  return payload;
}

/** The path that a click opens in this tab, when it leaves the settings page. */
export function unsavedNavigationTarget(
  event: Pick<
    MouseEvent,
    "target" | "button" | "metaKey" | "ctrlKey" | "shiftKey" | "altKey" | "defaultPrevented"
  >,
  location: Pick<Location, "origin" | "pathname">,
): string | null {
  if (event.defaultPrevented || event.button !== 0) return null;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null;
  const link = event.target instanceof Element ? event.target.closest("a") : null;
  if (!link?.href || link.hasAttribute("download")) return null;
  if (link.target && link.target !== "_self") return null;
  const url = new URL(link.href, location.origin);
  const trim = (path: string) => path.replace(/\/$/, "");
  if (url.origin !== location.origin || trim(url.pathname) === trim(location.pathname)) return null;
  return url.pathname + url.search + url.hash;
}

export type ParseImportResult =
  | { ok: true; overrides: AnyObj; version?: number }
  | { ok: false; error: string };

function isJsonObject(value: unknown): value is AnyObj {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function parseImportOverrides(text: string): ParseImportResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return { ok: false, error: "Invalid JSON file" };
  }
  if (!isJsonObject(parsed) || !isJsonObject(parsed.overrides)) {
    return { ok: false, error: 'File missing "overrides" object' };
  }
  const version = parsed.schema_version;
  return {
    ok: true,
    overrides: parsed.overrides,
    version: typeof version === "number" ? version : undefined,
  };
}

const SETTINGS_QUERY_KEY = ["system", "settings"] as const;
const RESET_RELOAD_FAILED = "Settings were reset on the server, but they could not be reloaded.";
const IMPORT_FAILED = "Failed to import settings";

function isSettingsSnapshot(data: unknown): data is SettingsSnapshot {
  return data != null && typeof data === "object";
}

/** Bodyless DELETE of all settings overrides, then one effective-settings read. */
export async function resetAllSettings(
  qc: QueryClient,
  setResetting: (value: boolean) => void,
  onReset?: (snapshot: SettingsSnapshot) => void,
): Promise<void> {
  setResetting(true);
  try {
    await qc.cancelQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });
    try {
      await resetSystemSettings();
    } catch {
      toast.error("Failed to reset settings");
      return;
    }
    let snapshot: SettingsSnapshot | undefined;
    try {
      const read = await getSystemSettings();
      if (!isSettingsSnapshot(read)) {
        toast.error(RESET_RELOAD_FAILED);
        return;
      }
      snapshot = read;
    } catch {
      toast.error(RESET_RELOAD_FAILED);
      return;
    }
    qc.setQueryData(SETTINGS_QUERY_KEY, snapshot);
    onReset?.(snapshot);
    toast.success("All settings reset to defaults");
    await qc.invalidateQueries({ queryKey: ["features"] });
  } catch {
    toast.error("Failed to reset settings");
  } finally {
    setResetting(false);
  }
}

/** The sections before the first read, so each tab can render. */
const EMPTY_SECTIONS: SettingsEditorSections = {
  misc: { naming: {} },
  auth: { openid_connect: {} },
  notifications: {
    smtp_config: {},
    email_notifications: {},
    gotify: {},
    ntfy: {},
    pushover: {},
    webhook: {},
  },
  torrents: { qbittorrent: {}, transmission: {}, sabnzbd: {}, native: {} },
  indexers: {
    prowlarr: {},
    jackett: {},
    native: {},
    quality_options: [],
    codec_options: [],
    title_scoring_rules: [],
    indexer_flag_scoring_rules: [],
    scoring_rule_sets: [],
  },
  metadata: { native: { tvmaze: {}, cinemeta: {} }, tmdb: {}, tvdb: {} },
  requests: { seerr: {} },
  subtitles: {
    native: {
      gestdown: {},
      tvsubtitles: {},
      yifysubtitles: {},
      subsource: {},
      opensubtitles: {},
      bsplayer: {},
      opensubtitlescom: {},
      addic7ed: {},
      subdl: {},
      napiprojekt: {},
      subtis: {},
      subtitulamos: {},
    },
    bazarr: {},
  },
  imports: {},
  updates: {},
  cloudflare: {},
  watchlists: { native: {} },
  streams: {},
  playback: {},
  prune: {},
  encode: { native: { enabled: false } },
  viewing_sync: { jellyfin: {} },
};
const SECTION_NAMES = Object.keys(EMPTY_SECTIONS) as SectionName[];

function sectionFromServer(name: SectionName, server: AnyObj): AnyObj {
  if (name === "misc") return initMiscFromServer(server);
  if (name === "indexers") return initIndexersFromServer(server);
  return structuredClone(server);
}

/** Take a new server value, but keep a draft that the administrator did not save. */
function reconcileSection(
  name: SectionName,
  local: AnyObj,
  previous: AnyObj | undefined,
  next: AnyObj,
): AnyObj {
  if (name === "misc") return reconcileMisc(local, previous, next);
  return previous && isSectionDirty(local, previous) ? local : sectionFromServer(name, next);
}

function withValueAt(section: AnyObj, path: string[], value: unknown): AnyObj {
  const next = structuredClone(section);
  let node = next;
  for (const key of path.slice(0, -1)) {
    if (typeof node[key] !== "object" || node[key] == null) node[key] = {};
    node = node[key] as AnyObj;
  }
  node[path.at(-1)!] = value;
  return next;
}

export function useSettingsEditor(args: { settings: SettingsSnapshot; loaded: boolean }) {
  const { settings, loaded } = args;
  const qc = useQueryClient();

  const [sections, setSections] = React.useState<SettingsEditorSections>(EMPTY_SECTIONS);
  // The server value that each draft started from.
  const base = React.useRef<Partial<SettingsEditorSections>>({});
  // A background read must not delete a draft. React Query keeps the identity of
  // a section that did not change.
  React.useEffect(() => {
    const before = base.current;
    const changed = SECTION_NAMES.filter(
      (name) => settings[name] && settings[name] !== before[name],
    );
    if (changed.length === 0) return;
    base.current = { ...before };
    for (const name of changed) base.current[name] = settings[name];
    setSections((local) => {
      const next = { ...local };
      for (const name of changed)
        next[name] = reconcileSection(name, local[name], before[name], settings[name]!);
      return next;
    });
  }, [settings]);

  /** Replace drafts with the values of a snapshot. */
  function adopt(snapshot: SettingsSnapshot, names: readonly SectionName[]) {
    base.current = { ...base.current };
    for (const name of names) base.current[name] = snapshot[name];
    setSections((local) => {
      const next = { ...local };
      for (const name of names) next[name] = sectionFromServer(name, snapshot[name] ?? {});
      return next;
    });
  }

  /** Read the settings again. Undefined when the read failed. */
  async function refreshSettings(): Promise<SettingsSnapshot | undefined> {
    await qc.invalidateQueries({ queryKey: SETTINGS_QUERY_KEY });
    if (qc.getQueryState(SETTINGS_QUERY_KEY)?.isInvalidated) return undefined;
    return qc.getQueryData<SettingsSnapshot>(SETTINGS_QUERY_KEY);
  }

  const dirtyTabs = React.useMemo(
    () => computeDirtyTabs(loaded, sections, settings),
    [loaded, sections, settings],
  );

  const isDirty = dirtyTabs.size > 0;

  const [saving, setSaving] = React.useState(false);
  const [resetting, setResetting] = React.useState(false);
  const [exporting, setExporting] = React.useState(false);
  const [importing, setImporting] = React.useState(false);
  // Set while the import waits for the administrator. `null` as the answer cancels it.
  const [answerImport, setAnswerImport] = React.useState<
    ((mode: ImportMode | null) => void) | null
  >(null);

  // One settings write at a time. The ref is authoritative (read synchronously
  // by entry points and retained callbacks); the state only drives rendering.
  const mutationLock = React.useRef(false);
  const [mutationPending, setMutationPending] = React.useState(false);
  function acquireMutation(): boolean {
    if (mutationLock.current) return false;
    mutationLock.current = true;
    setMutationPending(true);
    return true;
  }
  function releaseMutation() {
    mutationLock.current = false;
    setMutationPending(false);
  }
  // An older in-flight read must not overwrite drafts while a write is pending.
  const cancelSettingsRead = () => qc.cancelQueries({ queryKey: SETTINGS_QUERY_KEY, exact: true });

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const handler = (e: BeforeUnloadEvent) => {
      if (!isDirty || saving) return;
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [isDirty, saving]);

  const overrides = (settings.overrides ?? {}) as AnyObj;
  const defaults = (settings.defaults ?? {}) as AnyObj;

  function isOverridden(section: string, ...path: string[]): boolean {
    let obj: unknown = overrides[section];
    if (!obj) return false;
    for (const key of path) {
      if (obj == null || typeof obj !== "object") return false;
      obj = (obj as AnyObj)[key];
    }
    return obj !== undefined;
  }

  async function resetField(path: string[]) {
    if (!acquireMutation()) return;
    try {
      await cancelSettingsRead();
      try {
        await clearOverridePath({ path });
      } catch {
        toast.error("Failed to reset field");
        return;
      }
      toast.success("Field reset to default");
      const fresh = await refreshSettings();
      const [name, ...rest] = path as [SectionName, ...string[]];
      if (fresh?.[name] && rest.length > 0) {
        const value = structuredClone(getAt(fresh[name], rest));
        setSections((local) => ({ ...local, [name]: withValueAt(local[name], rest, value) }));
      }
      await qc.invalidateQueries({ queryKey: ["features"] });
    } catch {
      toast.error("Failed to reset field");
    } finally {
      releaseMutation();
    }
  }

  async function saveAllSettings() {
    if (!acquireMutation()) return;
    setSaving(true);
    try {
      const body = composeSavePayload(sections, dirtyTabs);
      await cancelSettingsRead();
      try {
        await updateSystemSettings({ ...body, revision: settings.revision });
      } catch (error) {
        // The draft stays, so the administrator can correct it.
        toast.error(validationErrorText(error) ?? apiErrorDetail(error, "Failed to save settings"));
        return;
      }
      toast.success("Settings saved.");
      await qc.invalidateQueries({ queryKey: qk.prune.all });
      await qc.invalidateQueries({ queryKey: qk.viewingSync.all });
      await qc.invalidateQueries({ queryKey: qk.encode.all });
      await qc.invalidateQueries({ queryKey: qk.diagnostics.encode() });
      // A saved draft becomes the server value, also where the server changed it.
      const fresh = await refreshSettings();
      if (fresh) adopt(fresh, Object.keys(body) as SectionName[]);
      await qc.invalidateQueries({ queryKey: ["features"] });
    } catch {
      toast.error("Failed to save settings");
    } finally {
      setSaving(false);
      releaseMutation();
    }
  }

  async function resetAll() {
    if (!acquireMutation()) return;
    try {
      await resetAllSettings(qc, setResetting, (snapshot) => adopt(snapshot, SECTION_NAMES));
    } finally {
      releaseMutation();
    }
  }

  async function exportSettings() {
    setExporting(true);
    try {
      let data;
      try {
        data = await exportSettingsApi();
      } catch {
        toast.error("Failed to export settings");
        return;
      }
      if (!data) {
        toast.error("Failed to export settings");
        return;
      }
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const ts = new Date().toISOString().replace(/[:.]/g, "-");
      a.download = `miramedia-settings-${ts}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast.success("Settings exported");
    } finally {
      setExporting(false);
    }
  }

  async function importSettings(file: File) {
    // A picker opened while idle can deliver its file after another write started.
    if (!acquireMutation()) return;
    try {
      setImporting(true);
      await cancelSettingsRead();
      const text = await file.text();
      const parsed = parseImportOverrides(text);
      if (!parsed.ok) {
        toast.error(parsed.error);
        return;
      }
      const mode = await new Promise<ImportMode | null>((resolve) =>
        // A function in state needs the updater form.
        setAnswerImport(() => resolve),
      );
      setAnswerImport(null);
      if (mode === null) return;
      try {
        await importSettingsApi({
          overrides: parsed.overrides as never,
          schema_version: parsed.version,
          mode,
        });
      } catch (err) {
        // A transport failure falls through to the generic import failure below.
        if (!(err instanceof ApiError)) throw err;
        toast.error(`Import rejected: ${apiErrorDetail(err, "see the server log.")}`);
        return;
      }
      toast.success(`Settings imported (${mode})`);
      await qc.invalidateQueries({ queryKey: ["system", "settings"] });
      await qc.invalidateQueries({ queryKey: ["features"] });
    } catch {
      toast.error(IMPORT_FAILED);
    } finally {
      setImporting(false);
      releaseMutation();
    }
  }

  function pickImportFile() {
    if (mutationLock.current) return;
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "application/json,.json";
    input.onchange = () => {
      const file = input.files?.[0];
      if (!file) return;
      // The handler must settle when importSettings rejects.
      void importSettings(file).catch(() => {
        setImporting(false);
      });
    };
    input.click();
  }

  /** Draft setter for user edits; rejected at call time while a settings write is pending. */
  const setPath =
    (name: SectionName): SetPath =>
    (path, value) => {
      if (mutationLock.current) return;
      setSections((local) => ({ ...local, [name]: withValueAt(local[name], path, value) }));
    };

  return {
    ...sections,
    setMiscPath: setPath("misc"),
    setAuthPath: setPath("auth"),
    setNotificationsPath: setPath("notifications"),
    setTorrentsPath: setPath("torrents"),
    setIndexersPath: setPath("indexers"),
    setMetadataPath: setPath("metadata"),
    setRequestsPath: setPath("requests"),
    setWatchlistsPath: setPath("watchlists"),
    setStreamsPath: setPath("streams"),
    setPrunePath: setPath("prune"),
    setEncodePath: setPath("encode"),
    setPlaybackPath: setPath("playback"),
    setSubtitlesPath: setPath("subtitles"),
    setImportsPath: setPath("imports"),
    setUpdatesPath: setPath("updates"),
    setCloudflarePath: setPath("cloudflare"),
    setViewingSyncPath: setPath("viewing_sync"),
    dirtyTabs,
    isDirty,
    saving,
    resetting,
    exporting,
    importing,
    mutationPending,
    saveAllSettings,
    resetAll,
    exportSettings,
    pickImportFile,
    answerImport,
    isOverridden,
    resetField,
    defaults,
    overrides,
  };
}
