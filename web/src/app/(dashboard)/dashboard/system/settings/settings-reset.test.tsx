// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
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

import { stubApiFetch } from "@/test-utils/api-fetch";
import SystemSettingsPage from "./page";
// The page loads its tabs on demand. Load this one here, so no wait below includes that time.
import "./tabs/playback-tab";
import { stableStringify, useSettingsEditor, type SettingsSnapshot } from "./use-settings-editor";

const mocks = vi.hoisted(() => ({
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/system/settings",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams("tab=playback"),
}));

vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));

vi.mock("sonner", () => ({
  toast: {
    error: (...args: unknown[]) => mocks.toastError(...args),
    success: (...args: unknown[]) => mocks.toastSuccess(...args),
  },
}));

const RELOAD_FAILED = "Settings were reset on the server, but they could not be reloaded.";

function settingsFixture(): SettingsSnapshot {
  return {
    misc: {
      image_directory: "/images",
      movie_directory: "/toml-movies",
      completed_torrent_path: "done",
      naming: { series: "{Series}" },
      show_libraries: [{ path: "/tv" }],
      movie_libraries: [{ path: "/films" }],
    },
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
      quality_options: [{ name: "1080p" }],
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
    streams: { enabled: true },
    playback: { buffer_seconds: 10 },
    prune: { enabled: false },
    encode: { native: { enabled: true, crf: 20 } },
    overrides: {},
    defaults: {
      misc: {
        movie_directory: "/schema-movies",
        image_directory: "/schema-images",
        naming: {},
      },
      auth: { session_timeout: 1 },
      prune: { enabled: true },
      encode: { native: { enabled: false } },
    },
  };
}

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

function mountEditor(settings: SettingsSnapshot) {
  const qc = createClient();
  const rendered = renderHook(
    (props: { settings: SettingsSnapshot }) =>
      useSettingsEditor({ settings: props.settings, loaded: true }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={qc}>{children}</QueryClientProvider>
      ),
      initialProps: { settings },
    },
  );
  return { qc, ...rendered };
}

async function readyEditor(settings: SettingsSnapshot) {
  const mounted = mountEditor(settings);
  await waitFor(() => expect(mounted.result.current.auth).toEqual(settings.auth));
  return mounted;
}

function editEverySection(current: ReturnType<typeof useSettingsEditor>) {
  current.setMiscPath(["movie_directory"], "/unsaved-movies");
  current.setMiscPath(["show_libraries", "0", "path"], "/unsaved-tv");
  current.setAuthPath(["session_timeout"], 99);
  current.setNotificationsPath(["smtp_config", "host"], "unsaved.example");
  current.setTorrentsPath(["native", "enabled"], false);
  current.setIndexersPath(["native", "enabled"], false);
  current.setIndexersPath(["minimum_seeders"], 99);
  current.setIndexersPath(["quality_options", "0", "name"], "EDITED");
  current.setMetadataPath(["tmdb", "region"], "ZZ");
  current.setRequestsPath(["seerr", "url"], "https://unsaved.example");
  current.setSubtitlesPath(["bazarr", "url"], "https://unsaved.example");
  current.setImportsPath(["enabled"], false);
  current.setUpdatesPath(["auto"], true);
  current.setCloudflarePath(["enabled"], true);
  current.setWatchlistsPath(["native", "enabled"], false);
  current.setStreamsPath(["enabled"], false);
  current.setPlaybackPath(["buffer_seconds"], 1);
  current.setPrunePath(["enabled"], true);
  current.setEncodePath(["native", "crf"], 99);
}

function expectMatchesSnapshot(
  current: ReturnType<typeof useSettingsEditor>,
  settings: SettingsSnapshot,
) {
  expect(stableStringify(current.misc)).toBe(stableStringify(settings.misc));
  expect(stableStringify(current.auth)).toBe(stableStringify(settings.auth));
  expect(stableStringify(current.notifications)).toBe(stableStringify(settings.notifications));
  expect(stableStringify(current.torrents)).toBe(stableStringify(settings.torrents));
  expect(stableStringify(current.indexers)).toBe(stableStringify(settings.indexers));
  expect(stableStringify(current.metadata)).toBe(stableStringify(settings.metadata));
  expect(stableStringify(current.requests)).toBe(stableStringify(settings.requests));
  expect(stableStringify(current.subtitles)).toBe(stableStringify(settings.subtitles));
  expect(stableStringify(current.imports)).toBe(stableStringify(settings.imports));
  expect(stableStringify(current.updates)).toBe(stableStringify(settings.updates));
  expect(stableStringify(current.cloudflare)).toBe(stableStringify(settings.cloudflare));
  expect(stableStringify(current.watchlists)).toBe(stableStringify(settings.watchlists));
  expect(stableStringify(current.streams)).toBe(stableStringify(settings.streams));
  expect(stableStringify(current.playback)).toBe(stableStringify(settings.playback));
  expect(stableStringify(current.prune)).toBe(stableStringify(settings.prune));
  expect(stableStringify(current.encode)).toBe(stableStringify(settings.encode));
  expect(current.dirtyTabs.size).toBe(0);
}

let api: ReturnType<typeof stubApiFetch>;

describe("useSettingsEditor reset all", () => {
  beforeEach(() => {
    api = stubApiFetch({
      "DELETE /api/v1/system/settings": () => ({ status: 204 }),
      "GET /api/v1/system/settings": () => ({ body: settingsFixture() }),
    });
    mocks.toastError.mockReset();
    mocks.toastSuccess.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("drops unsaved edits when DELETE and GET return the same effective settings", async () => {
    const settings = settingsFixture();
    const { result, qc } = await readyEditor(settings);
    qc.setQueryData(["system", "settings"], { misc: { movie_directory: "/stale" } });
    act(() => editEverySection(result.current));
    expect(result.current.auth).toMatchObject({ session_timeout: 99 });
    expect(result.current.dirtyTabs.size).toBeGreaterThan(0);

    api.routes["GET /api/v1/system/settings"] = () => ({ body: settings });
    await act(async () => {
      await result.current.resetAll();
    });

    expect(result.current.dirtyTabs.size).toBe(0);
    expectMatchesSnapshot(result.current, settings);
    expect(result.current.misc).toMatchObject({ movie_directory: "/toml-movies" });
    expect(result.current.resetting).toBe(false);
    expect(qc.getQueryData(["system", "settings"])).toEqual(settings);
    expect(mocks.toastSuccess).toHaveBeenCalledWith("All settings reset to defaults");
    expect(api.callsTo("DELETE /api/v1/system/settings")).toHaveLength(1);
    expect(api.callsTo("GET /api/v1/system/settings")).toHaveLength(1);
  });

  it("keeps the effective TOML value when it differs from the schema default", async () => {
    const settings = settingsFixture();
    const { result } = await readyEditor(settings);
    act(() => {
      result.current.setMiscPath(["movie_directory"], "/unsaved-movies");
      result.current.setAuthPath(["session_timeout"], 99);
    });

    api.routes["GET /api/v1/system/settings"] = () => ({ body: settings });
    await act(async () => {
      await result.current.resetAll();
    });

    expect(result.current.misc).toMatchObject({ movie_directory: "/toml-movies" });
    expect(result.current.auth).toMatchObject({ session_timeout: 30 });
    expect(result.current.encode).toMatchObject({ native: { enabled: true, crf: 20 } });
    expect(result.current.prune).toMatchObject({ enabled: false });
    expect(result.current.dirtyTabs.size).toBe(0);
  });

  it("keeps local edits when reload fails, then a later reset can finish", async () => {
    const settings = settingsFixture();
    const { result, qc } = await readyEditor(settings);
    act(() => {
      result.current.setAuthPath(["session_timeout"], 99);
      result.current.setNotificationsPath(["smtp_config", "host"], "unsaved.example");
    });

    api.routes["GET /api/v1/system/settings"] = () => ({
      status: 500,
      body: { detail: "Fetch to https://leak.example/private failed" },
    });
    await act(async () => {
      await result.current.resetAll();
    });

    expect(result.current.auth).toMatchObject({ session_timeout: 99 });
    expect(result.current.notifications).toMatchObject({
      smtp_config: { host: "unsaved.example" },
    });
    expect(result.current.dirtyTabs.has("auth")).toBe(true);
    expect(result.current.dirtyTabs.has("notifications")).toBe(true);
    expect(result.current.resetting).toBe(false);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(mocks.toastError).toHaveBeenCalledWith(RELOAD_FAILED);
    expect(JSON.stringify(mocks.toastError.mock.calls)).not.toContain("leak.example");
    expect(qc.getQueryData(["system", "settings"])).toBeUndefined();

    api.routes["GET /api/v1/system/settings"] = () => ({ body: settings });
    await act(async () => {
      await result.current.resetAll();
    });

    expect(result.current.auth).toMatchObject({ session_timeout: 30 });
    expect(result.current.notifications).toMatchObject({
      smtp_config: { host: "mail.example" },
    });
    expect(result.current.dirtyTabs.size).toBe(0);
    expect(result.current.resetting).toBe(false);
    expect(mocks.toastSuccess).toHaveBeenCalledWith("All settings reset to defaults");
  });

  it("keeps local edits when DELETE fails", async () => {
    const settings = settingsFixture();
    const { result } = await readyEditor(settings);
    act(() => result.current.setAuthPath(["session_timeout"], 99));

    api.routes["DELETE /api/v1/system/settings"] = () => ({
      status: 500,
      body: { detail: "nope" },
    });
    await act(async () => {
      await result.current.resetAll();
    });

    expect(result.current.auth).toMatchObject({ session_timeout: 99 });
    expect(result.current.dirtyTabs.has("auth")).toBe(true);
    expect(result.current.resetting).toBe(false);
    expect(mocks.toastSuccess).not.toHaveBeenCalled();
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to reset settings");
    expect(api.callsTo("GET /api/v1/system/settings")).toHaveLength(0);
  });

  it("keeps a dirty misc slice when a later refetch changes another slice", async () => {
    const settings = settingsFixture();
    const { result, rerender } = await readyEditor(settings);
    act(() => result.current.setMiscPath(["movie_directory"], "/local-movies"));

    const refreshed: SettingsSnapshot = {
      ...settings,
      misc: { ...settings.misc, image_directory: "/new-images" },
    };
    rerender({ settings: refreshed });
    await waitFor(() =>
      expect(result.current.misc).toMatchObject({ image_directory: "/new-images" }),
    );

    expect(result.current.misc).toMatchObject({
      movie_directory: "/local-movies",
      image_directory: "/new-images",
      completed_torrent_path: "done",
    });
    expect(result.current.dirtyTabs.has("libraries")).toBe(true);
    expect(result.current.dirtyTabs.has("general")).toBe(false);
  });

  it("does not restore a discarded edit when a refetch arrives after reset", async () => {
    const settings = settingsFixture();
    const { result, rerender } = await readyEditor(settings);
    act(() => result.current.setMiscPath(["movie_directory"], "/discard-me"));

    api.routes["GET /api/v1/system/settings"] = () => ({ body: settings });
    await act(async () => {
      await result.current.resetAll();
    });
    expect(result.current.misc).toMatchObject({ movie_directory: "/toml-movies" });

    act(() => result.current.setMiscPath(["movie_directory"], "/after-reset"));
    const refreshed: SettingsSnapshot = {
      ...settings,
      misc: { ...settings.misc, image_directory: "/refetched-images" },
    };
    rerender({ settings: refreshed });
    await waitFor(() =>
      expect(result.current.misc).toMatchObject({ image_directory: "/refetched-images" }),
    );

    expect(result.current.misc).toMatchObject({
      movie_directory: "/after-reset",
      image_directory: "/refetched-images",
    });
    expect(stableStringify(result.current.misc)).not.toContain("/discard-me");
  });
});

describe("settings page reset all", () => {
  const DELETE_SETTINGS = "DELETE /api/v1/system/settings";

  beforeEach(() => {
    api = stubApiFetch({
      [DELETE_SETTINGS]: () => ({ status: 204 }),
      "GET /api/v1/system/settings": () => ({ body: settingsFixture() }),
      "GET /api/v1/system/settings/schema": () => ({ body: [] }),
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  async function clickResetAll() {
    const qc = createClient();
    render(
      <QueryClientProvider client={qc}>
        <SystemSettingsPage />
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Reset All" }));
    // Let a request that did not wait for the confirmation reach the network stub.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(api.callsTo(DELETE_SETTINGS)).toHaveLength(0);
    return screen.findByRole("alertdialog");
  }

  it("sends no reset request when the admin cancels", async () => {
    const dialog = await clickResetAll();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(api.callsTo(DELETE_SETTINGS)).toHaveLength(0);
  });

  it("sends one reset request when the admin confirms, also after a double click", async () => {
    const dialog = await clickResetAll();
    const confirm = within(dialog).getByRole("button", { name: "Reset All" });
    fireEvent.click(confirm);
    fireEvent.click(confirm);

    await waitFor(() =>
      expect(mocks.toastSuccess).toHaveBeenCalledWith("All settings reset to defaults"),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(api.callsTo(DELETE_SETTINGS)).toHaveLength(1);
  });

  it.each([
    ["succeeds", 204],
    ["fails", 500],
  ])("returns the focus to the Reset All button when the reset %s", async (_name, status) => {
    let answer!: () => void;
    api.routes[DELETE_SETTINGS] = () =>
      new Promise((resolve) => (answer = () => resolve({ status })));
    const dialog = await clickResetAll();
    fireEvent.click(within(dialog).getByRole("button", { name: "Reset All" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    const button = screen.getByRole("button", { name: "Reset All" });
    expect(button).toHaveProperty("disabled", true);

    await act(async () => answer());
    await waitFor(() => expect(button).toHaveProperty("disabled", false));
    await waitFor(() => expect(document.activeElement).toBe(button));
  });
});
