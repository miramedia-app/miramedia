"use client";

import * as React from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { knownErrorText } from "@/lib/api/error-detail";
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
import { newRowKey } from "./_shared";

export const LIBRARY_MISC_KEYS = new Set([
  "show_directory",
  "movie_directory",
  "show_libraries",
  "movie_libraries",
  "naming",
]);
const TORRENT_MISC_KEYS = new Set(["completed_torrent_path", "incomplete_torrent_path"]);
type MiscTab = "general" | "libraries" | "torrents";
export function settingsTabForPath([section, key]: string[]): string {
  if (section === "misc")
    return LIBRARY_MISC_KEYS.has(key ?? "")
      ? "libraries"
      : TORRENT_MISC_KEYS.has(key ?? "")
        ? "torrents"
        : "general";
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
    ...(["general", "libraries", "torrents"] as const).map((tab) =>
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
};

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

  if (
    isSectionDirty(
      { misc: splitMisc(local.misc, "general"), cloudflare: local.cloudflare },
      { misc: splitMisc(server.misc, "general"), cloudflare: server.cloudflare },
    )
  ) {
    dirty.add("general");
  }
  if (
    isSectionDirty(splitMisc(local.misc, "libraries"), splitMisc(server.misc, "libraries")) ||
    isSectionDirty(local.prune, server.prune)
  )
    dirty.add("libraries");
  if (isSectionDirty(local.encode, server.encode)) dirty.add("encodes");
  if (
    isSectionDirty(local.torrents, server.torrents) ||
    isSectionDirty(splitMisc(local.misc, "torrents"), splitMisc(server.misc, "torrents"))
  )
    dirty.add("torrents");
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
  const miscSlices = (["general", "libraries", "torrents"] as const).filter((tab) =>
    dirtyTabs.has(tab),
  );
  if (miscSlices.length)
    payload.misc = stripRowKeys(
      Object.assign({}, ...miscSlices.map((tab) => splitMisc(local.misc, tab))),
    ) as SettingsUpdate["misc"];
  if (dirtyTabs.has("libraries")) payload.prune = local.prune;
  if (dirtyTabs.has("encodes")) payload.encode = local.encode;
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

export type ParseImportResult = { ok: true; overrides: AnyObj } | { ok: false; error: string };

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
  return { ok: true, overrides: parsed.overrides };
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

/** Draft setter for user edits; rejected at call time while a settings write is pending. */
function makeNested<T extends AnyObj>(
  setter: React.Dispatch<React.SetStateAction<T>>,
  locked: React.RefObject<boolean>,
): SetPath {
  return (path, value) => {
    if (locked.current) return;
    setter((prev) => {
      const next = structuredClone(prev) as AnyObj;
      let node: AnyObj = next;
      for (let i = 0; i < path.length - 1; i++) {
        const k = path[i]!;
        if (typeof node[k] !== "object" || node[k] == null) node[k] = {};
        node = node[k] as AnyObj;
      }
      node[path[path.length - 1]!] = value;
      return next as T;
    });
  };
}

export function useSettingsEditor(args: { settings: SettingsSnapshot; loaded: boolean }) {
  const { settings, loaded } = args;
  const qc = useQueryClient();

  const [misc, setMisc] = React.useState<AnyObj>({ naming: {} });
  const [auth, setAuth] = React.useState<AnyObj>({ openid_connect: {} });
  const [notifications, setNotifications] = React.useState<AnyObj>({
    smtp_config: {},
    email_notifications: {},
    gotify: {},
    ntfy: {},
    pushover: {},
  });
  const [torrents, setTorrents] = React.useState<AnyObj>({
    qbittorrent: {},
    transmission: {},
    sabnzbd: {},
    native: {},
  });
  const [indexers, setIndexers] = React.useState<AnyObj>({
    prowlarr: {},
    jackett: {},
    native: {},
    quality_options: [],
    codec_options: [],
    title_scoring_rules: [],
    indexer_flag_scoring_rules: [],
    scoring_rule_sets: [],
  });
  const [cloudflare, setCloudflare] = React.useState<AnyObj>({});
  const [metadata, setMetadata] = React.useState<AnyObj>({
    native: { tvmaze: {}, cinemeta: {} },
    tmdb: {},
    tvdb: {},
  });
  const [requests, setRequests] = React.useState<AnyObj>({ seerr: {} });
  const [watchlists, setWatchlists] = React.useState<AnyObj>({ native: {} });
  const [streams, setStreams] = React.useState<AnyObj>({});
  const [prune, setPrune] = React.useState<AnyObj>({});
  const [encode, setEncode] = React.useState<AnyObj>({ native: { enabled: false } });
  const [playback, setPlayback] = React.useState<AnyObj>({});
  const [subtitles, setSubtitles] = React.useState<AnyObj>({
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
  });
  const [imports, setImports] = React.useState<AnyObj>({});
  const [updates, setUpdates] = React.useState<AnyObj>({});

  // Sync local state when query reloads — one effect per section so an edit
  // in one tab doesn't re-clone the other ten. React Query's structural
  // sharing keeps slice identity stable across refetches when values match.
  const previousMisc = React.useRef<AnyObj | undefined>(undefined);
  React.useEffect(() => {
    if (settings.misc) {
      const previous = previousMisc.current;
      setMisc((local) => reconcileMisc(local, previous, settings.misc!));
      previousMisc.current = settings.misc;
    }
  }, [settings.misc]);
  React.useEffect(() => {
    if (settings.prune) setPrune(structuredClone(settings.prune));
  }, [settings.prune]);
  React.useEffect(() => {
    if (settings.encode) setEncode(structuredClone(settings.encode));
  }, [settings.encode]);
  React.useEffect(() => {
    if (settings.auth) setAuth(structuredClone(settings.auth));
  }, [settings.auth]);
  React.useEffect(() => {
    if (settings.notifications) setNotifications(structuredClone(settings.notifications));
  }, [settings.notifications]);
  React.useEffect(() => {
    if (settings.torrents) setTorrents(structuredClone(settings.torrents));
  }, [settings.torrents]);
  React.useEffect(() => {
    if (settings.indexers) setIndexers(initIndexersFromServer(settings.indexers));
  }, [settings.indexers]);
  React.useEffect(() => {
    if (settings.metadata) setMetadata(structuredClone(settings.metadata));
  }, [settings.metadata]);
  React.useEffect(() => {
    if (settings.requests) setRequests(structuredClone(settings.requests));
  }, [settings.requests]);
  React.useEffect(() => {
    if (settings.watchlists) setWatchlists(structuredClone(settings.watchlists));
  }, [settings.watchlists]);
  React.useEffect(() => {
    if (settings.streams) setStreams(structuredClone(settings.streams));
  }, [settings.streams]);
  React.useEffect(() => {
    if (settings.playback) setPlayback(structuredClone(settings.playback));
  }, [settings.playback]);
  React.useEffect(() => {
    if (settings.subtitles) setSubtitles(structuredClone(settings.subtitles));
  }, [settings.subtitles]);
  React.useEffect(() => {
    if (settings.imports) setImports(structuredClone(settings.imports));
  }, [settings.imports]);
  React.useEffect(() => {
    if (settings.updates) setUpdates(structuredClone(settings.updates));
  }, [settings.updates]);
  React.useEffect(() => {
    if (settings.cloudflare) setCloudflare(structuredClone(settings.cloudflare));
  }, [settings.cloudflare]);

  const dirtyTabs = React.useMemo(
    () =>
      computeDirtyTabs(
        loaded,
        {
          misc,
          auth,
          notifications,
          torrents,
          indexers,
          metadata,
          requests,
          watchlists,
          streams,
          playback,
          prune,
          encode,
          subtitles,
          imports,
          updates,
          cloudflare,
        },
        {
          misc: settings.misc,
          auth: settings.auth,
          notifications: settings.notifications,
          torrents: settings.torrents,
          indexers: settings.indexers,
          metadata: settings.metadata,
          requests: settings.requests,
          watchlists: settings.watchlists,
          streams: settings.streams,
          playback: settings.playback,
          prune: settings.prune,
          encode: settings.encode,
          subtitles: settings.subtitles,
          imports: settings.imports,
          updates: settings.updates,
          cloudflare: settings.cloudflare,
        },
      ),
    [
      loaded,
      misc,
      auth,
      notifications,
      torrents,
      indexers,
      metadata,
      requests,
      watchlists,
      streams,
      playback,
      prune,
      encode,
      subtitles,
      imports,
      updates,
      cloudflare,
      settings.misc,
      settings.auth,
      settings.notifications,
      settings.torrents,
      settings.indexers,
      settings.metadata,
      settings.requests,
      settings.watchlists,
      settings.streams,
      settings.playback,
      settings.prune,
      settings.encode,
      settings.subtitles,
      settings.imports,
      settings.updates,
      settings.cloudflare,
    ],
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
      if (path[0] === "misc") {
        setMisc((local) => {
          const next = structuredClone(local);
          let node = next;
          let fallback: unknown = defaults.misc;
          for (const key of path.slice(1, -1)) {
            if (!node[key] || typeof node[key] !== "object") node[key] = {};
            node = node[key] as AnyObj;
            fallback =
              fallback && typeof fallback === "object" ? (fallback as AnyObj)[key] : undefined;
          }
          const key = path.at(-1)!;
          const value =
            fallback && typeof fallback === "object" ? (fallback as AnyObj)[key] : undefined;
          if (value === undefined) delete node[key];
          else node[key] = structuredClone(value);
          return next;
        });
      }
      toast.success("Field reset to default");
      await qc.invalidateQueries({ queryKey: ["system", "settings"] });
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
      const body = composeSavePayload(
        {
          misc,
          auth,
          notifications,
          torrents,
          indexers,
          metadata,
          requests,
          watchlists,
          streams,
          playback,
          prune,
          encode,
          subtitles,
          imports,
          updates,
          cloudflare,
        },
        dirtyTabs,
      );
      await cancelSettingsRead();
      try {
        await updateSystemSettings({ ...body, revision: settings.revision });
      } catch (error) {
        // The draft stays, so the administrator can correct it.
        toast.error(knownErrorText(error) ?? "Failed to save settings");
        return;
      }
      toast.success("Settings saved.");
      await qc.invalidateQueries({ queryKey: qk.prune.all });
      await qc.invalidateQueries({ queryKey: qk.encode.all });
      await qc.invalidateQueries({ queryKey: qk.diagnostics.encode() });
      await qc.invalidateQueries({ queryKey: ["system", "settings"] });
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
      await resetAllSettings(qc, setResetting, (snapshot) => {
        previousMisc.current = snapshot.misc as AnyObj | undefined;
        setMisc(initMiscFromServer((snapshot.misc ?? {}) as AnyObj));
        setAuth(structuredClone((snapshot.auth ?? {}) as AnyObj));
        setNotifications(structuredClone((snapshot.notifications ?? {}) as AnyObj));
        setTorrents(structuredClone((snapshot.torrents ?? {}) as AnyObj));
        setIndexers(initIndexersFromServer((snapshot.indexers ?? {}) as AnyObj));
        setMetadata(structuredClone((snapshot.metadata ?? {}) as AnyObj));
        setRequests(structuredClone((snapshot.requests ?? {}) as AnyObj));
        setWatchlists(structuredClone((snapshot.watchlists ?? {}) as AnyObj));
        setStreams(structuredClone((snapshot.streams ?? {}) as AnyObj));
        setPlayback(structuredClone((snapshot.playback ?? {}) as AnyObj));
        setPrune(structuredClone((snapshot.prune ?? {}) as AnyObj));
        setEncode(structuredClone((snapshot.encode ?? {}) as AnyObj));
        setSubtitles(structuredClone((snapshot.subtitles ?? {}) as AnyObj));
        setImports(structuredClone((snapshot.imports ?? {}) as AnyObj));
        setUpdates(structuredClone((snapshot.updates ?? {}) as AnyObj));
        setCloudflare(structuredClone((snapshot.cloudflare ?? {}) as AnyObj));
      });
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
        await importSettingsApi({ overrides: parsed.overrides as never, mode });
      } catch (err) {
        // A transport failure falls through to the generic import failure below.
        if (!(err instanceof ApiError)) throw err;
        toast.error("Import rejected — see server logs.");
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

  return {
    misc,
    setMiscPath: makeNested(setMisc, mutationLock),
    auth,
    setAuthPath: makeNested(setAuth, mutationLock),
    notifications,
    setNotificationsPath: makeNested(setNotifications, mutationLock),
    torrents,
    setTorrentsPath: makeNested(setTorrents, mutationLock),
    indexers,
    setIndexersPath: makeNested(setIndexers, mutationLock),
    metadata,
    setMetadataPath: makeNested(setMetadata, mutationLock),
    requests,
    setRequestsPath: makeNested(setRequests, mutationLock),
    watchlists,
    setWatchlistsPath: makeNested(setWatchlists, mutationLock),
    streams,
    setStreamsPath: makeNested(setStreams, mutationLock),
    prune,
    setPrunePath: makeNested(setPrune, mutationLock),
    encode,
    setEncodePath: makeNested(setEncode, mutationLock),
    playback,
    setPlaybackPath: makeNested(setPlayback, mutationLock),
    subtitles,
    setSubtitlesPath: makeNested(setSubtitles, mutationLock),
    imports,
    setImportsPath: makeNested(setImports, mutationLock),
    updates,
    setUpdatesPath: makeNested(setUpdates, mutationLock),
    cloudflare,
    setCloudflarePath: makeNested(setCloudflare, mutationLock),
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
