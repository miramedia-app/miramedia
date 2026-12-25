import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";

const mocks = vi.hoisted(() => ({
  error: vi.fn(),
  success: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    error: mocks.error,
    success: mocks.success,
  },
}));

import { stubApiFetch } from "@/test-utils/api-fetch";
import {
  composeSavePayload,
  computeDirtyTabs,
  initIndexersFromServer,
  initMiscFromServer,
  isSectionDirty,
  keyRows,
  parseImportOverrides,
  resetAllSettings,
  splitIndexer,
  splitMisc,
  reconcileMisc,
  settingsTabForPath,
  stableStringify,
  stripRowKeys,
} from "./use-settings-editor";

describe("stableStringify", () => {
  it("ignores synthetic _key so dirty detection is not permanent", () => {
    expect(stableStringify({ a: 1, _key: "x" })).toBe(stableStringify({ a: 1, _key: "y" }));
    expect(stableStringify({ a: 1, _key: "x" })).toBe(stableStringify({ a: 1 }));
  });

  it("sorts object keys for stable comparison", () => {
    expect(stableStringify({ b: 1, a: 2 })).toBe(stableStringify({ a: 2, b: 1 }));
  });

  it("deep-ignores _key inside nested arrays/objects", () => {
    const withKeys = {
      quality_options: [{ name: "1080p", _key: "a" }],
    };
    const withoutKeys = {
      quality_options: [{ name: "1080p" }],
    };
    expect(stableStringify(withKeys)).toBe(stableStringify(withoutKeys));
  });
});

describe("keyRows / stripRowKeys", () => {
  it("attaches _key to object rows and preserves existing keys", () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue("generated-key");
    const keyed = keyRows([{ name: "1080p" }, { name: "720p", _key: "kept" }]) as Array<
      Record<string, unknown>
    >;
    expect(keyed[0]).toEqual({ name: "1080p", _key: "generated-key" });
    expect(keyed[1]).toEqual({ name: "720p", _key: "kept" });
    vi.restoreAllMocks();
  });

  it("passes non-arrays through unchanged", () => {
    expect(keyRows(undefined)).toBeUndefined();
    expect(keyRows("x")).toBe("x");
  });

  it("deep-strips every _key before API submit", () => {
    expect(
      stripRowKeys({
        quality_options: [{ name: "1080p", _key: "a" }],
        nested: { _key: "gone", keep: 1 },
      }),
    ).toEqual({
      quality_options: [{ name: "1080p" }],
      nested: { keep: 1 },
    });
  });
});

describe("initMiscFromServer / initIndexersFromServer", () => {
  it("ensures naming exists and keys misc library lists", () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue("lib-key");
    const next = initMiscFromServer({
      show_libraries: [{ path: "/shows" }],
      movie_libraries: [{ path: "/movies", _key: "kept" }],
    });
    expect(next.naming).toEqual({});
    expect(next.show_libraries).toEqual([{ path: "/shows", _key: "lib-key" }]);
    expect(next.movie_libraries).toEqual([{ path: "/movies", _key: "kept" }]);
    vi.restoreAllMocks();
  });

  it("keys indexer scoring lists used by scores-tab", () => {
    vi.spyOn(crypto, "randomUUID").mockReturnValue("idx-key");
    const next = initIndexersFromServer({
      prowlarr: { url: "http://x" },
      quality_options: [{ name: "1080p" }],
      codec_options: [{ name: "x264", _key: "kept" }],
      title_scoring_rules: [{ pattern: "REMUX" }],
      indexer_flag_scoring_rules: [{ flag: "freeleech" }],
    });
    expect(next.prowlarr).toEqual({ url: "http://x" });
    expect(next.quality_options).toEqual([{ name: "1080p", _key: "idx-key" }]);
    expect(next.codec_options).toEqual([{ name: "x264", _key: "kept" }]);
    expect(next.title_scoring_rules).toEqual([{ pattern: "REMUX", _key: "idx-key" }]);
    expect(next.indexer_flag_scoring_rules).toEqual([{ flag: "freeleech", _key: "idx-key" }]);
    vi.restoreAllMocks();
  });
});

describe("splitIndexer", () => {
  it("separates provider keys from scoring keys", () => {
    const indexers = {
      prowlarr: { url: "http://x" },
      jackett: {},
      quality_options: [{ name: "1080p" }],
      minimum_seeders: 1,
    };
    expect(splitIndexer(indexers, "providers")).toEqual({
      prowlarr: { url: "http://x" },
      jackett: {},
    });
    expect(splitIndexer(indexers, "scoring")).toEqual({
      quality_options: [{ name: "1080p" }],
      minimum_seeders: 1,
    });
  });
});

describe("isSectionDirty / computeDirtyTabs", () => {
  const emptyLocal = {
    misc: { naming: {} },
    auth: { openid_connect: {} },
    notifications: {},
    torrents: {},
    indexers: {},
    metadata: {},
    requests: {},
    watchlists: {},
    streams: {},
    playback: {},
    prune: {},
    viewing_sync: {},
    encode: {},
    subtitles: {},
    imports: {},
    updates: {},
    cloudflare: {},
  };

  it("is not dirty when original section is undefined (not yet loaded)", () => {
    expect(isSectionDirty({ a: 1 }, undefined)).toBe(false);
  });

  it("is dirty when loaded slice differs, ignoring _key", () => {
    expect(isSectionDirty({ a: 1, _key: "x" }, { a: 1 })).toBe(false);
    expect(isSectionDirty({ a: 2 }, { a: 1 })).toBe(true);
  });

  it("returns no dirty tabs until loaded", () => {
    expect(
      computeDirtyTabs(false, emptyLocal, {
        misc: { naming: {} },
        cloudflare: {},
      }),
    ).toEqual(new Set());
  });

  it("marks every section independently, including general misc+cloudflare and indexer split", () => {
    const server = {
      misc: { naming: {} },
      cloudflare: {},
      auth: { openid_connect: {} },
      notifications: {},
      torrents: {},
      indexers: {
        prowlarr: { url: "http://a" },
        quality_options: [{ name: "1080p" }],
      },
      metadata: {},
      requests: {},
      watchlists: {},
      subtitles: {},
      imports: {},
      updates: {},
    };
    const local = {
      ...emptyLocal,
      misc: { naming: { series: "changed" } },
      cloudflare: { enabled: true },
      auth: { openid_connect: { enabled: true } },
      notifications: { smtp_config: { host: "x" } },
      torrents: { qbittorrent: { url: "http://q" } },
      indexers: {
        prowlarr: { url: "http://b" },
        quality_options: [{ name: "720p" }],
      },
      metadata: { tmdb: { api_key: "k" } },
      requests: { seerr: { url: "http://s" } },
      watchlists: { native: { enabled: false } },
      subtitles: { bazarr: { url: "http://z" } },
      imports: { enabled: true },
      updates: { check_interval: 1 },
    };
    expect(computeDirtyTabs(true, local, server)).toEqual(
      new Set([
        "general",
        "libraries",
        "torrents",
        "indexers",
        "scores",
        "notifications",
        "metadata",
        "requests",
        "watchlists",
        "subtitles",
        "imports",
        "updates",
        "auth",
      ]),
    );
  });

  it("keeps indexers and scores dirty flags independent", () => {
    const server = {
      misc: { naming: {} },
      cloudflare: {},
      indexers: {
        prowlarr: { url: "http://a" },
        quality_options: [{ name: "1080p" }],
      },
    };
    const onlyProviders = {
      ...emptyLocal,
      indexers: {
        prowlarr: { url: "http://b" },
        quality_options: [{ name: "1080p" }],
      },
    };
    const onlyScoring = {
      ...emptyLocal,
      indexers: {
        prowlarr: { url: "http://a" },
        quality_options: [{ name: "720p" }],
      },
    };
    expect(computeDirtyTabs(true, onlyProviders, server)).toEqual(new Set(["indexers"]));
    expect(computeDirtyTabs(true, onlyScoring, server)).toEqual(new Set(["scores"]));
  });
});

describe("composeSavePayload", () => {
  const local = {
    misc: { show_libraries: [{ path: "/s", _key: "m" }] },
    auth: { openid_connect: {} },
    notifications: { smtp_config: {} },
    torrents: { qbittorrent: {} },
    indexers: { quality_options: [{ name: "1080p", _key: "i" }] },
    metadata: { tmdb: {} },
    requests: { seerr: {} },
    watchlists: { native: { enabled: false } },
    streams: { enabled: true },
    playback: { continue_watching: true },
    prune: {},
    viewing_sync: {},
    encode: {},
    subtitles: { bazarr: {} },
    imports: {},
    updates: {},
    cloudflare: { enabled: true },
  };

  it("includes only dirty sections and strips _key from misc and indexers", () => {
    expect(
      composeSavePayload(local, new Set(["general", "libraries", "indexers", "watchlists"])),
    ).toEqual({
      misc: { show_libraries: [{ path: "/s" }] },
      cloudflare: { enabled: true },
      prune: {},
      indexers: { quality_options: [{ name: "1080p" }] },
      watchlists: { native: { enabled: false } },
    });
  });

  it("maps scores dirty tab onto the indexers section", () => {
    expect(composeSavePayload(local, new Set(["scores"]))).toEqual({
      indexers: { quality_options: [{ name: "1080p" }] },
    });
  });

  it("returns an empty object when nothing is dirty", () => {
    expect(composeSavePayload(local, new Set())).toEqual({});
  });
});

describe("parseImportOverrides", () => {
  const invalid = { ok: false, error: "Invalid JSON file" } as const;
  const missing = { ok: false, error: 'File missing "overrides" object' } as const;
  const nested = {
    password: "keep-me",
    misc: { naming: { series: "x" }, tags: [null, "a"] },
    enabled: false,
    count: 0,
  };

  it.each([
    ["malformed JSON", "{", invalid],
    ["a null root", "null", missing],
    ["an array root", "[]", missing],
    ["a string root", JSON.stringify("root"), missing],
    ["a number root", "0", missing],
    ["a boolean root", "false", missing],
    ["absent overrides", "{}", missing],
    ["null overrides", JSON.stringify({ overrides: null }), missing],
    ["array overrides", JSON.stringify({ overrides: [] }), missing],
    ["nonempty array overrides", JSON.stringify({ overrides: [{ id: 1 }] }), missing],
    ["string overrides", JSON.stringify({ overrides: "x" }), missing],
    ["number overrides", JSON.stringify({ overrides: 1 }), missing],
    ["boolean overrides", JSON.stringify({ overrides: true }), missing],
  ])("rejects %s", (_name, text, expected) => {
    expect(parseImportOverrides(text)).toEqual(expected);
  });

  it.each([
    ["empty overrides", {}],
    ["nested overrides", nested],
  ])("keeps %s", (_name, overrides) => {
    expect(parseImportOverrides(JSON.stringify({ extra: true, overrides }))).toEqual({
      ok: true,
      overrides,
    });
  });
});

describe("resetAllSettings", () => {
  function createQueryClient() {
    return new QueryClient({ defaultOptions: { queries: { retry: false } } });
  }

  const DELETE = "DELETE /api/v1/system/settings";
  const GET = "GET /api/v1/system/settings";
  let api: ReturnType<typeof stubApiFetch>;

  beforeEach(() => {
    vi.clearAllMocks();
    api = stubApiFetch({ [DELETE]: () => ({ status: 204 }), [GET]: () => ({ body: {} }) });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("sends a bodyless DELETE, stores the reloaded snapshot, invalidates features, and clears resetting", async () => {
    const snapshot = {
      misc: { movie_directory: "/toml-movies" },
      defaults: { misc: { movie_directory: "/schema-movies" } },
    };
    api.routes[GET] = () => ({ body: snapshot });
    const queryClient = createQueryClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const cancelSpy = vi.spyOn(queryClient, "cancelQueries");
    const onReset = vi.fn();
    const setResetting = vi.fn();

    await resetAllSettings(queryClient, setResetting, onReset);

    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: ["system", "settings"], exact: true });
    expect(api.callsTo(DELETE)).toHaveLength(1);
    expect(api.callsTo(DELETE)[0].body).toBeUndefined();
    expect(api.callsTo(GET)).toHaveLength(1);
    expect(onReset).toHaveBeenCalledWith(snapshot);
    expect(queryClient.getQueryData(["system", "settings"])).toEqual(snapshot);
    expect(mocks.success).toHaveBeenCalledTimes(1);
    expect(mocks.success).toHaveBeenCalledWith("All settings reset to defaults");
    expect(mocks.error).not.toHaveBeenCalled();
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["features"] });
    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["system", "settings"] });
    expect(setResetting.mock.calls).toEqual([[true], [false]]);
  });

  it("shows error feedback without success or invalidation when the API returns an error", async () => {
    api.routes[DELETE] = () => ({ status: 500, body: { detail: "nope" } });
    const queryClient = createQueryClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const setResetting = vi.fn();

    await resetAllSettings(queryClient, setResetting);

    expect(api.callsTo(DELETE)).toHaveLength(1);
    expect(mocks.error).toHaveBeenCalledTimes(1);
    expect(mocks.error).toHaveBeenCalledWith("Failed to reset settings");
    expect(mocks.success).not.toHaveBeenCalled();
    expect(invalidateSpy).not.toHaveBeenCalled();
    expect(api.callsTo(GET)).toHaveLength(0);
    expect(setResetting.mock.calls).toEqual([[true], [false]]);
  });

  it("shows error feedback without success or invalidation when the request throws", async () => {
    api.routes[DELETE] = () => {
      throw new Error("network");
    };
    const queryClient = createQueryClient();
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const setResetting = vi.fn();

    await resetAllSettings(queryClient, setResetting);

    expect(api.callsTo(DELETE)).toHaveLength(1);
    expect(mocks.error).toHaveBeenCalledTimes(1);
    expect(mocks.error).toHaveBeenCalledWith("Failed to reset settings");
    expect(mocks.success).not.toHaveBeenCalled();
    expect(invalidateSpy).not.toHaveBeenCalled();
    expect(api.callsTo(GET)).toHaveLength(0);
    expect(setResetting.mock.calls).toEqual([[true], [false]]);
  });

  it("does not claim success when settings cannot be reloaded after DELETE", async () => {
    api.routes[GET] = () => ({
      status: 500,
      body: { detail: "Fetch to https://leak.example/private failed" },
    });
    const queryClient = createQueryClient();
    const onReset = vi.fn();
    const setResetting = vi.fn();

    await resetAllSettings(queryClient, setResetting, onReset);

    expect(onReset).not.toHaveBeenCalled();
    expect(mocks.success).not.toHaveBeenCalled();
    expect(mocks.error).toHaveBeenCalledWith(
      "Settings were reset on the server, but they could not be reloaded.",
    );
    expect(JSON.stringify(mocks.error.mock.calls)).not.toContain("leak.example");
    expect(queryClient.getQueryData(["system", "settings"])).toBeUndefined();
    expect(setResetting.mock.calls).toEqual([[true], [false]]);
  });
});

describe("misc tab isolation", () => {
  const server = {
    misc: {
      image_directory: "/images",
      movie_directory: "/movies",
      completed_torrent_path: "done",
      naming: {},
    },
    prune: {},
    viewing_sync: {},
    encode: {},
    cloudflare: {},
  };
  const local = {
    misc: server.misc,
    prune: {},
    viewing_sync: {},
    encode: {},
    cloudflare: {},
    auth: {},
    notifications: {},
    torrents: {},
    indexers: {},
    metadata: {},
    requests: {},
    watchlists: {},
    streams: {},
    playback: {},
    subtitles: {},
    imports: {},
    updates: {},
  };
  it.each([
    ["movie_directory", "libraries"],
    ["image_directory", "general"],
    ["completed_torrent_path", "torrents"],
    ["auto_download_interval_hours", "torrents"],
    ["indexer_query_result_retention_days", "indexers"],
    ["auto_pick_confidence_threshold", "imports"],
  ])("routes and tracks %s independently", (key, tab) => {
    expect(
      computeDirtyTabs(true, { ...local, misc: { ...server.misc, [key]: "changed" } }, server),
    ).toEqual(new Set([tab]));
    expect(settingsTabForPath(["misc", key])).toBe(tab);
  });
  it("separates library, general, and torrent misc values", () => {
    expect(splitMisc(server.misc, "libraries")).toEqual({ movie_directory: "/movies", naming: {} });
    expect(splitMisc(server.misc, "general")).toEqual({ image_directory: "/images" });
    expect(splitMisc(server.misc, "torrents")).toEqual({ completed_torrent_path: "done" });
  });
  it("saves only selected misc slices", () => {
    expect(composeSavePayload(local, new Set(["libraries"]))).toEqual({
      misc: { movie_directory: "/movies", naming: {} },
      prune: {},
    });
    expect(composeSavePayload(local, new Set(["general"]))).toEqual({
      misc: { image_directory: "/images" },
      cloudflare: {},
    });
    expect(composeSavePayload(local, new Set(["torrents"]))).toEqual({
      misc: { completed_torrent_path: "done" },
      torrents: {},
    });
  });
  it("preserves other dirty slices after a field reset or server refetch", () => {
    const edited = {
      ...server.misc,
      movie_directory: "/local",
      completed_torrent_path: "local-done",
    };
    const refreshed = { ...server.misc, image_directory: "/new-images" };
    expect(reconcileMisc(edited, server.misc, refreshed)).toEqual({
      ...refreshed,
      movie_directory: "/local",
      completed_torrent_path: "local-done",
    });
  });
  it("replaces all misc slices on an intentional full reset", () => {
    expect(
      reconcileMisc({ ...server.misc, movie_directory: "/dirty" }, undefined, server.misc),
    ).toEqual(server.misc);
  });
  it("tracks prune and native encode independently", () => {
    expect(
      computeDirtyTabs(
        true,
        { ...local, prune: { enabled: true }, encode: { native: { enabled: true } } },
        server,
      ),
    ).toEqual(new Set(["libraries", "encodes"]));
    expect(settingsTabForPath(["encode", "native", "enabled"])).toBe("encodes");
    expect(settingsTabForPath(["prune", "apply"])).toBe("libraries");
  });
});
