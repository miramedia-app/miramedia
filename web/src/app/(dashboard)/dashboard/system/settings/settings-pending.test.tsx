// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import type { ReactNode } from "react";

import { stubApiFetch, type ApiCall, type ApiReply, type ApiRoute } from "@/test-utils/api-fetch";
import { getSystemSettings } from "@/lib/api/gen/endpoints/system/system";
import { OverrideMarker } from "./_marker";
import SystemSettingsPage from "./page";
// The page loads its tabs on demand. Load them here, so no wait below includes that time.
import "./tabs/general-tab";
import "./tabs/playback-tab";
import { OverrideCtx, type OverrideCtxValue } from "./_shared";
import {
  stableStringify,
  unsavedNavigationTarget,
  useSettingsEditor,
  type SettingsSnapshot,
} from "./use-settings-editor";

const nav = vi.hoisted(() => ({ search: "" }));

const mocks = vi.hoisted(() => ({
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/system/settings",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));

vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));

vi.mock("sonner", () => ({
  toast: {
    error: (...args: unknown[]) => mocks.toastError(...args),
    success: (...args: unknown[]) => mocks.toastSuccess(...args),
    info: vi.fn(),
  },
}));

function installDomShims() {
  const proto = HTMLElement.prototype;
  if (!proto.hasPointerCapture) proto.hasPointerCapture = () => false;
  if (!proto.setPointerCapture) proto.setPointerCapture = () => {};
  if (!proto.releasePointerCapture) proto.releasePointerCapture = () => {};
  if (!proto.scrollIntoView) proto.scrollIntoView = () => {};
  if (!("ResizeObserver" in globalThis)) {
    class ResizeObserverShim {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", ResizeObserverShim);
  }
}

installDomShims();

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  let reject: (reason?: unknown) => void = () => {};
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function settingsFixture(): SettingsSnapshot {
  return {
    misc: { frontend_url: "https://old.example", timezone: "Europe/London", naming: {} },
    auth: { session_timeout: 30, openid_connect: { enabled: false } },
    notifications: {
      smtp_config: { host: "mail.example" },
      email_notifications: {},
      gotify: {},
      ntfy: {},
      pushover: {},
    },
    torrents: { native: { enabled: true }, qbittorrent: {}, transmission: {}, sabnzbd: {} },
    indexers: {
      prowlarr: {},
      jackett: {},
      native: { enabled: true },
      quality_options: [],
      codec_options: [],
      title_scoring_rules: [],
      indexer_flag_scoring_rules: [],
      scoring_rule_sets: [],
      minimum_seeders: 2,
    },
    metadata: { native: { tvmaze: {}, cinemeta: {} }, tmdb: { region: "US" }, tvdb: {} },
    requests: { seerr: { url: "https://seerr.example" } },
    subtitles: { bazarr: { url: "https://bazarr.example" } },
    imports: { enabled: true },
    updates: { auto: false },
    cloudflare: { enabled: false },
    watchlists: { native: { enabled: true } },
    streams: { enabled: true, hls_cache_max_gb: 10 },
    playback: { buffer_seconds: 10 },
    prune: { enabled: false },
    encode: { native: { enabled: true, crf: 20 } },
    viewing_sync: { enabled: false, jellyfin: { url: "" } },
    overrides: { misc: { frontend_url: "https://old.example" } },
    defaults: { misc: { frontend_url: "https://default.example" } },
  };
}

// Server-side state behind the mocked API. Settings reads return a copy of
// `stored` unless a test queues a gated read.
let stored: SettingsSnapshot;
let queuedReads: Array<Promise<ApiReply>> = [];
let api: ReturnType<typeof stubApiFetch>;
// installDomShims stubs globals for the whole file, so restore only fetch.
const realFetch = globalThis.fetch;

const GET_SETTINGS = "GET /api/v1/system/settings";
const PUT_SETTINGS = "PUT /api/v1/system/settings";
const DELETE_SETTINGS = "DELETE /api/v1/system/settings";
const IMPORT = "POST /api/v1/system/settings/import";
const CLEAR = "POST /api/v1/system/settings/override/clear";

function settingsReads() {
  return api.callsTo(GET_SETTINGS).length;
}

/** Replace one route for its next call only; later calls use the default again. */
function once(key: string, route: ApiRoute) {
  const original = api.routes[key]!;
  api.routes[key] = (call) => {
    api.routes[key] = original;
    return route(call);
  };
}

function queueRead() {
  const read = deferred<ApiReply>();
  queuedReads.push(read.promise);
  return read;
}

function serveGet(): Promise<ApiReply> {
  const queued = queuedReads.shift();
  return queued ?? Promise.resolve({ body: structuredClone(stored) });
}

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

const EMPTY: SettingsSnapshot = {};

/** Real settings query feeding the real editor, as the page does. */
function useEditorWithQuery() {
  const query = useQuery({
    queryKey: ["system", "settings"],
    queryFn: async () => {
      return (await getSystemSettings()) as unknown as SettingsSnapshot;
    },
  });
  // Keep last good data editable after a failed refetch so draft retention is observable.
  return useSettingsEditor({ settings: query.data ?? EMPTY, loaded: query.data !== undefined });
}

let qc: QueryClient;

function Providers({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

async function readyEditor() {
  const rendered = renderHook(() => useEditorWithQuery(), { wrapper: Providers });
  await waitFor(() => expect(rendered.result.current.streams).toEqual(stored.streams));
  return rendered;
}

type Editor = ReturnType<typeof useSettingsEditor>;

function sections(editor: Editor) {
  return stableStringify({
    misc: editor.misc,
    auth: editor.auth,
    notifications: editor.notifications,
    torrents: editor.torrents,
    indexers: editor.indexers,
    metadata: editor.metadata,
    requests: editor.requests,
    subtitles: editor.subtitles,
    imports: editor.imports,
    updates: editor.updates,
    cloudflare: editor.cloudflare,
    watchlists: editor.watchlists,
    streams: editor.streams,
    playback: editor.playback,
    prune: editor.prune,
    encode: editor.encode,
    viewing_sync: editor.viewing_sync,
  });
}

function editEverySection(editor: Editor) {
  editor.setMiscPath(["frontend_url"], "https://pending.example");
  editor.setAuthPath(["session_timeout"], 99);
  editor.setNotificationsPath(["smtp_config", "host"], "pending.example");
  editor.setTorrentsPath(["native", "enabled"], false);
  editor.setIndexersPath(["minimum_seeders"], 99);
  editor.setMetadataPath(["tmdb", "region"], "ZZ");
  editor.setRequestsPath(["seerr", "url"], "https://pending.example");
  editor.setSubtitlesPath(["bazarr", "url"], "https://pending.example");
  editor.setImportsPath(["enabled"], false);
  editor.setUpdatesPath(["auto"], true);
  editor.setCloudflarePath(["enabled"], true);
  editor.setWatchlistsPath(["native", "enabled"], false);
  editor.setStreamsPath(["hls_cache_max_gb"], 99);
  editor.setPlaybackPath(["buffer_seconds"], 1);
  editor.setPrunePath(["enabled"], true);
  editor.setEncodePath(["native", "crf"], 99);
  editor.setViewingSyncPath(["enabled"], true);
}

function putBody(call = 0) {
  return api.callsTo(PUT_SETTINGS)[call]!.body as SettingsSnapshot;
}

/** Make the settings draft dirty and render it before any mutation starts. */
function editCache(result: { current: Editor }, value: number) {
  act(() => result.current.setStreamsPath(["hls_cache_max_gb"], value));
  expect(result.current.streams.hls_cache_max_gb).toBe(value);
}

/** The API merges partial patches per section. */
function persist(body: SettingsSnapshot) {
  const next = structuredClone(stored) as Record<string, unknown>;
  for (const [key, value] of Object.entries(structuredClone(body))) {
    next[key] = { ...(next[key] as object), ...(value as object) };
  }
  stored = next as SettingsSnapshot;
}

function servePut(call: ApiCall): ApiReply {
  persist(call.body as SettingsSnapshot);
  return { body: {} };
}

/** Deferred PUT; resolving it with a 2xx reply persists the submitted body. */
function gatePut() {
  const gate = deferred<ApiReply>();
  once(PUT_SETTINGS, async (call) => {
    const res = await gate.promise;
    if ((res.status ?? 200) < 400) servePut(call);
    return res;
  });
  return gate;
}

function fileGate() {
  const text = deferred<string>();
  return { text, file: { text: vi.fn(() => text.promise) } as unknown as File };
}

let pickedInputs: HTMLInputElement[] = [];

async function deliverFile(input: HTMLInputElement, file: File) {
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  await act(async () => {
    input.onchange?.(new Event("change"));
  });
}

beforeEach(() => {
  qc = createClient();
  stored = settingsFixture();
  queuedReads = [];
  pickedInputs = [];
  nav.search = "";
  api = stubApiFetch({
    "GET /api/v1/system/settings/schema": () => ({ body: [] }),
    [GET_SETTINGS]: serveGet,
    [PUT_SETTINGS]: servePut,
    [IMPORT]: () => ({ body: {} }),
    [CLEAR]: () => ({ body: {} }),
    [DELETE_SETTINGS]: () => ({ status: 204 }),
  });
  vi.spyOn(HTMLInputElement.prototype, "click").mockImplementation(function (
    this: HTMLInputElement,
  ) {
    if (this.type === "file") pickedInputs.push(this);
  });
});

afterEach(() => {
  cleanup();
  qc.clear();
  vi.restoreAllMocks();
  globalThis.fetch = realFetch;
  mocks.toastError.mockReset();
  mocks.toastSuccess.mockReset();
});

describe("settings editor pending boundary", () => {
  it("rejects edits during a save and its refresh, then accepts new edits", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const put = gatePut();
    act(() => void result.current.saveAllSettings());
    expect(result.current.mutationPending).toBe(true);
    expect(result.current.saving).toBe(true);

    act(() => result.current.setStreamsPath(["hls_cache_max_gb"], 30));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);

    const refresh = queueRead();
    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(settingsReads()).toBe(2));
    expect(result.current.mutationPending).toBe(true);
    act(() => result.current.setStreamsPath(["hls_cache_max_gb"], 40));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);

    await act(async () => refresh.resolve({ body: structuredClone(stored) }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(putBody().streams).toMatchObject({ hls_cache_max_gb: 20 });
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(result.current.dirtyTabs.size).toBe(0);
    expect(result.current.saving).toBe(false);

    editCache(result, 30);
    expect(result.current.dirtyTabs.has("playback")).toBe(true);
  });

  it("rejects every draft setter, including retained ones, while a save is pending", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);
    const retained = result.current;
    const before = sections(result.current);

    const put = gatePut();
    act(() => void result.current.saveAllSettings());
    act(() => editEverySection(retained));
    act(() => editEverySection(result.current));
    expect(sections(result.current)).toBe(before);

    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(putBody()).toEqual({
      streams: { enabled: true, hls_cache_max_gb: 20 },
      playback: { buffer_seconds: 10 },
    });
    // The retained setter reads the live guard, so it works again after release.
    act(() => retained.setAuthPath(["session_timeout"], 45));
    expect(result.current.auth).toMatchObject({ session_timeout: 45 });
  });

  it("keeps the lock through a failed refresh and keeps the draft", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const refresh = queueRead();
    act(() => void result.current.saveAllSettings());
    await waitFor(() => expect(settingsReads()).toBe(2));
    expect(result.current.mutationPending).toBe(true);

    await act(async () => refresh.resolve({ status: 503, body: { detail: "unavailable" } }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(result.current.dirtyTabs.has("playback")).toBe(true);

    await act(async () => result.current.saveAllSettings());
    await waitFor(() => expect(result.current.dirtyTabs.size).toBe(0));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(result.current.mutationPending).toBe(false);
  });

  it("releases after a returned or thrown save error and keeps the draft for retry", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const rejected = gatePut();
    act(() => void result.current.saveAllSettings());
    await act(async () => rejected.resolve({ status: 422, body: { detail: "invalid" } }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(result.current.dirtyTabs.has("playback")).toBe(true);

    const thrown = deferred<ApiReply>();
    once(PUT_SETTINGS, () => thrown.promise);
    act(() => void result.current.saveAllSettings());
    expect(result.current.mutationPending).toBe(true);
    await act(async () => thrown.reject(new TypeError("network")));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(mocks.toastError).toHaveBeenCalledTimes(2);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();

    await act(async () => result.current.saveAllSettings());
    await waitFor(() => expect(result.current.dirtyTabs.size).toBe(0));
    expect(stored.streams).toMatchObject({ hls_cache_max_gb: 20 });
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Settings saved.");
  });

  it("serializes duplicate saves in the same tick", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const put = gatePut();
    act(() => {
      void result.current.saveAllSettings();
      void result.current.saveAllSettings();
    });
    expect(result.current.saving).toBe(true);
    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(PUT_SETTINGS)).toHaveLength(1);
    expect(result.current.dirtyTabs.size).toBe(0);
    expect(mocks.toastSuccess).toHaveBeenCalledTimes(1);
  });

  it("rejects Reset All, field reset, and import while a save owns the lock", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);
    // Picker opened while idle; its file arrives after Save starts.
    act(() => result.current.pickImportFile());
    expect(pickedInputs).toHaveLength(1);
    const late = fileGate();

    const put = gatePut();
    act(() => {
      void result.current.saveAllSettings();
      void result.current.resetAll();
      void result.current.resetField(["misc", "frontend_url"]);
    });
    await deliverFile(pickedInputs[0]!, late.file);
    act(() => result.current.pickImportFile());

    expect(pickedInputs).toHaveLength(1);
    expect(late.file.text).not.toHaveBeenCalled();
    expect(result.current.mutationPending).toBe(true);
    expect(result.current.saving).toBe(true);
    expect(result.current.resetting).toBe(false);
    expect(result.current.importing).toBe(false);
    expect(result.current.streams.hls_cache_max_gb).toBe(20);

    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(DELETE_SETTINGS)).toHaveLength(0);
    expect(api.callsTo(IMPORT)).toHaveLength(0);
    expect(api.callsTo(CLEAR)).toHaveLength(0);
    expect(result.current.streams.hls_cache_max_gb).toBe(20);
    expect(result.current.dirtyTabs.size).toBe(0);

    // A later deliberate import goes through.
    act(() => result.current.pickImportFile());
    const later = fileGate();
    await deliverFile(pickedInputs[1]!, later.file);
    expect(result.current.importing).toBe(true);
    await act(async () => later.text.resolve(JSON.stringify({ overrides: { misc: {} } })));
    await waitFor(() => expect(result.current.answerImport).not.toBeNull());
    expect(result.current.mutationPending).toBe(true);
    await act(async () => result.current.answerImport?.("merge"));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(IMPORT)[0]!.body).toEqual({ overrides: { misc: {} }, mode: "merge" });
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Settings imported (merge)");
  });

  it("keeps a draft when a background read brings new values", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    persist({ streams: { enabled: false }, playback: { buffer_seconds: 44 } });
    await act(async () => qc.invalidateQueries({ queryKey: ["system", "settings"] }));

    // The edited section stays. A section without a draft takes the server value.
    expect(result.current.streams).toEqual({ enabled: true, hls_cache_max_gb: 20 });
    await waitFor(() => expect(result.current.playback).toEqual({ buffer_seconds: 44 }));
    expect([...result.current.dirtyTabs]).toEqual(["playback"]);
  });

  it("takes the server form of a saved credential", async () => {
    stored.requests = { seerr: { api_key: "********" } };
    const { result } = await readyEditor();
    act(() => result.current.setRequestsPath(["seerr", "api_key"], "new-key"));
    // The server answers with the same mask as before the save.
    once(PUT_SETTINGS, () => ({ body: {} }));

    await act(async () => result.current.saveAllSettings());

    expect(result.current.requests).toEqual({ seerr: { api_key: "********" } });
    expect(result.current.dirtyTabs.size).toBe(0);
  });

  it("rejects Save while a field reset is pending", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const clear = deferred<ApiReply>();
    once(CLEAR, () => clear.promise);
    act(() => {
      void result.current.resetField(["misc", "frontend_url"]);
      void result.current.saveAllSettings();
    });
    expect(result.current.mutationPending).toBe(true);
    expect(result.current.saving).toBe(false);
    act(() => result.current.setStreamsPath(["hls_cache_max_gb"], 30));

    persist({ misc: { frontend_url: "https://default.example" } });
    await act(async () => clear.resolve({ body: {} }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(PUT_SETTINGS)).toHaveLength(0);
    expect(result.current.misc).toMatchObject({ frontend_url: "https://default.example" });
    expect(result.current.streams.hls_cache_max_gb).toBe(20);

    await act(async () => result.current.saveAllSettings());
    await waitFor(() => expect(result.current.dirtyTabs.size).toBe(0));
    expect(putBody()).toMatchObject({ streams: { hls_cache_max_gb: 20 } });
  });

  it("rejects Save while Reset All is pending and keeps the reset result", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    const del = deferred<ApiReply>();
    once(DELETE_SETTINGS, () => del.promise);
    act(() => {
      void result.current.resetAll();
      void result.current.saveAllSettings();
    });
    expect(result.current.resetting).toBe(true);
    expect(result.current.saving).toBe(false);
    expect(result.current.mutationPending).toBe(true);

    await act(async () => del.resolve({ status: 204 }));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(PUT_SETTINGS)).toHaveLength(0);
    expect(result.current.streams.hls_cache_max_gb).toBe(10);
    expect(result.current.dirtyTabs.size).toBe(0);
    expect(mocks.toastSuccess).toHaveBeenCalledWith("All settings reset to defaults");
  });

  it("rejects Save while an import is reading its file", async () => {
    const { result } = await readyEditor();
    editCache(result, 20);

    act(() => result.current.pickImportFile());
    const gate = fileGate();
    await deliverFile(pickedInputs[0]!, gate.file);
    expect(result.current.importing).toBe(true);

    act(() => void result.current.saveAllSettings());
    expect(result.current.saving).toBe(false);
    expect(result.current.importing).toBe(true);
    expect(result.current.mutationPending).toBe(true);

    await act(async () => gate.text.resolve("not json"));
    await waitFor(() => expect(result.current.mutationPending).toBe(false));
    expect(api.callsTo(PUT_SETTINGS)).toHaveLength(0);
    expect(result.current.importing).toBe(false);
    expect(result.current.streams.hls_cache_max_gb).toBe(20);

    await act(async () => result.current.saveAllSettings());
    await waitFor(() => expect(result.current.dirtyTabs.size).toBe(0));
  });

  it("releases the lock on every import failure", async () => {
    const { result } = await readyEditor();
    const failures: Array<(gate: ReturnType<typeof fileGate>) => void> = [
      (gate) => gate.text.reject(new Error("read failed")),
      (gate) => gate.text.resolve("{}"),
      (gate) => {
        once(IMPORT, () => {
          throw new TypeError("network");
        });
        gate.text.resolve(JSON.stringify({ overrides: {} }));
      },
    ];
    for (const fail of failures) {
      act(() => result.current.pickImportFile());
      const gate = fileGate();
      await deliverFile(pickedInputs.at(-1)!, gate.file);
      expect(result.current.mutationPending).toBe(true);
      await act(async () => fail(gate));
      // Only the valid file of the last failure asks for the import mode.
      await act(async () => result.current.answerImport?.("merge"));
      await waitFor(() => expect(result.current.mutationPending).toBe(false));
      expect(result.current.importing).toBe(false);
    }
    expect(mocks.toastSuccess).not.toHaveBeenCalled();

    editCache(result, 20);
    await act(async () => result.current.saveAllSettings());
    await waitFor(() => expect(result.current.dirtyTabs.size).toBe(0));
  });

  it("blocks a memoized OverrideMarker reset during a save, then allows it", async () => {
    function MarkerHarness() {
      const editor = useEditorWithQuery();
      // Memoized like page.tsx: the context keeps the first resetField closure.
      const ctx = React.useMemo<OverrideCtxValue>(
        () => ({
          isOverridden: editor.isOverridden,
          defaults: editor.defaults,
          resetField: editor.resetField,
        }),
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [editor.overrides, editor.defaults],
      );
      return (
        <OverrideCtx.Provider value={ctx}>
          <OverrideMarker path={["misc", "frontend_url"]} />
          <button type="button" onClick={() => void editor.saveAllSettings()}>
            save
          </button>
          <button type="button" onClick={() => editor.setStreamsPath(["hls_cache_max_gb"], 20)}>
            edit
          </button>
          <output>{editor.mutationPending ? "pending" : "idle"}</output>
        </OverrideCtx.Provider>
      );
    }
    render(<MarkerHarness />, { wrapper: Providers });
    const reset = await screen.findByRole("button", { name: "Reset misc.frontend_url to default" });
    fireEvent.click(screen.getByRole("button", { name: "edit" }));

    const put = gatePut();
    fireEvent.click(screen.getByRole("button", { name: "save" }));
    expect(screen.getByRole("status").textContent).toBe("pending");
    fireEvent.click(reset);
    expect(api.callsTo(CLEAR)).toHaveLength(0);

    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("idle"));
    fireEvent.click(reset);
    await waitFor(() => expect(mocks.toastSuccess).toHaveBeenCalledWith("Field reset to default"));
    expect(api.callsTo(CLEAR)[0]!.body).toEqual({ path: ["misc", "frontend_url"] });
  });
});

describe("settings page pending boundary", () => {
  function renderPage(search: string) {
    nav.search = search;
    render(<SystemSettingsPage />, { wrapper: Providers });
  }

  const PENDING_NOTICE = /settings controls are unavailable/i;

  it("blocks native playback input changes until the save settles", async () => {
    renderPage("tab=playback");
    // First "0" placeholder is the HLS cache max size field.
    const [input] = (await screen.findAllByPlaceholderText("0", undefined, {
      timeout: 3000,
    })) as HTMLInputElement[];
    if (!input) throw new Error("missing HLS cache input");
    expect(input.value).toBe("10");
    fireEvent.change(input, { target: { value: "20" } });
    expect(input.value).toBe("20");

    const put = gatePut();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(PENDING_NOTICE)).toBeTruthy();
    const editorRegion = input.closest("[aria-busy]")!;
    expect(editorRegion.getAttribute("aria-busy")).toBe("true");
    expect(editorRegion.hasAttribute("inert")).toBe(true);
    expect(screen.getByRole("button", { name: "Reset All" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Import" })).toHaveProperty("disabled", true);

    fireEvent.change(input, { target: { value: "30" } });
    expect(input.value).toBe("20");

    await act(async () => put.resolve({ body: {} }));
    await waitFor(() => expect(screen.queryByText(PENDING_NOTICE)).toBeNull());
    expect(editorRegion.hasAttribute("inert")).toBe(false);
    expect(putBody().streams).toMatchObject({ hls_cache_max_gb: 20 });
    expect(input.value).toBe("20");
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", true);

    fireEvent.change(input, { target: { value: "30" } });
    expect(input.value).toBe("30");
    expect(screen.getByText("1 unsaved section")).toBeTruthy();
  });

  it("keeps the editor and draft when the post-save refresh fails, then retries inline", async () => {
    renderPage("tab=playback");
    const [input] = (await screen.findAllByPlaceholderText("0", undefined, {
      timeout: 3000,
    })) as HTMLInputElement[];
    if (!input) throw new Error("missing HLS cache input");
    fireEvent.change(input, { target: { value: "20" } });

    const refresh = queueRead();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await act(async () => refresh.resolve({ status: 503, body: { detail: "unavailable" } }));
    await waitFor(() => expect(screen.queryByText(PENDING_NOTICE)).toBeNull());

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Failed to refresh settings");
    expect(screen.queryByText("Failed to load settings")).toBeNull();
    expect(input.isConnected).toBe(true);
    expect(input.value).toBe("20");
    expect(screen.getByText("1 unsaved section")).toBeTruthy();

    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(input.value).toBe("20");
    expect(screen.queryByText(/unsaved section/)).toBeNull();
  });

  // Renders every IANA zone in the popup, so allow for a loaded runner.
  it("blocks an open timezone popup during an import and allows it afterwards", async () => {
    renderPage("");
    await screen.findByPlaceholderText("https://miramedia.example.com", undefined, {
      timeout: 10_000,
    });
    // The native picker opens while idle; the popup is opened before its file arrives.
    // (Clicking Save would itself dismiss the popup as an outside press.)
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    expect(pickedInputs).toHaveLength(1);

    // A combobox takes no name from content, so find the trigger by its text.
    const trigger = screen.getByText("Europe/London").closest("button")!;
    fireEvent.click(trigger);
    const search = await screen.findByPlaceholderText("Search timezone...");
    // The popup is portaled out of the editor's DOM subtree.
    expect(search.closest("[aria-busy]")).toBeNull();

    const gate = fileGate();
    await deliverFile(pickedInputs[0]!, gate.file);
    expect(await screen.findByText(PENDING_NOTICE)).toBeTruthy();
    expect(screen.getByPlaceholderText("Search timezone...")).toBe(search);

    // Each blocked selection must not select: a selection would also close the popup.
    const expectPopupOpen = () => {
      expect(trigger.getAttribute("aria-expanded")).toBe("true");
      expect(screen.getByPlaceholderText("Search timezone...")).toBe(search);
    };
    fireEvent.click(screen.getByRole("option", { name: "Server Default" }));
    expectPopupOpen();
    fireEvent.keyDown(search, { key: "Enter" });
    expectPopupOpen();
    fireEvent.keyDown(search, { key: "ArrowDown" });
    fireEvent.keyDown(search, { key: "Enter" });
    expectPopupOpen();
    expect(trigger.textContent).toContain("Europe/London");
    expect(screen.queryByText(/unsaved section/)).toBeNull();

    fireEvent.keyDown(search, { key: "Escape" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    await waitFor(() => expect(screen.queryByPlaceholderText("Search timezone...")).toBeNull());

    await act(async () => gate.text.resolve(JSON.stringify({ overrides: {} })));
    fireEvent.click(await screen.findByRole("button", { name: "Merge" }));
    await waitFor(() => expect(screen.queryByText(PENDING_NOTICE)).toBeNull());
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Settings imported (merge)");
    expect(trigger.textContent).toContain("Europe/London");

    fireEvent.click(trigger);
    const reopened = await screen.findByPlaceholderText("Search timezone...");
    // The popup opens on the current zone, so narrow to the item to pick with Enter.
    fireEvent.change(reopened, { target: { value: "Server" } });
    await screen.findByRole("option", { name: "Server Default" });
    fireEvent.keyDown(reopened, { key: "ArrowDown" });
    fireEvent.keyDown(reopened, { key: "Enter" });
    await waitFor(() => expect(trigger.textContent).toContain("Server Default"));
    expect(screen.getByText("1 unsaved section")).toBeTruthy();
  }, 15_000);
});

describe("unsavedNavigationTarget", () => {
  const here = { origin: "http://localhost", pathname: "/dashboard/system/settings" };
  function click(html: string, init: MouseEventInit = {}) {
    document.body.innerHTML = html;
    let event: MouseEvent | undefined;
    document.addEventListener("click", (e) => (event = e), { once: true, capture: true });
    document
      .querySelector("[data-hit]")!
      .dispatchEvent(new MouseEvent("click", { bubbles: true, ...init }));
    return unsavedNavigationTarget(event!, here);
  }

  it("finds only links that leave the page in this tab", () => {
    const link = (attrs: string) => `<a ${attrs}><b data-hit>Go</b></a>`;
    expect(click(link('href="http://localhost/dashboard/movies?x=1"'))).toBe(
      "/dashboard/movies?x=1",
    );
    expect(click(link('href="http://localhost/dashboard/system/settings/?tab=auth"'))).toBeNull();
    expect(click(link('href="https://example.org/a"'))).toBeNull();
    expect(click(link('href="http://localhost/dashboard" target="_blank"'))).toBeNull();
    expect(click(link('href="http://localhost/dashboard"'), { metaKey: true })).toBeNull();
    expect(click("<button data-hit>No link</button>")).toBeNull();
  });
});
