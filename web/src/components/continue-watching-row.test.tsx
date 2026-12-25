// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Toaster } from "sonner";

import type { ContinueWatchingItem } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";
import { ContinueWatchingRow } from "./continue-watching-row";

const playback = vi.hoisted(() => ({
  remux: true,
  pipelines: [] as { start: number; signal: AbortSignal; disposed: boolean }[],
}));

const catalog = vi.hoisted(() => ({
  items: [] as ContinueWatchingItem[],
  error: null as unknown,
}));

const features = vi.hoisted(() => ({
  continue_watching: true,
  streaming: true,
  watchlists: false,
}));

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({
    continue_watching: features.continue_watching,
    streaming: features.streaming,
    ready: true,
    watchlists: features.watchlists,
    custom_lists: false,
    downloads: false,
  }),
}));

vi.mock("@/hooks/use-playback-progress", () => ({
  usePlaybackProgress: () => ({
    initialProgress: null,
    reporter: {
      flush: () => {},
      report: () => {},
      dispose: () => {},
      clearProgress: async () => true,
    },
  }),
}));

vi.mock("@/lib/video-player-subtitles", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  runPlaybackLoad: async (opts: {
    signal: AbortSignal;
    streamUrl: string;
    onDirect: (url: string) => void;
    playWithMediabunny: (
      source: { type: "url"; url: string },
      signal: AbortSignal,
    ) => Promise<void>;
  }) => {
    if (playback.remux) {
      try {
        await opts.playWithMediabunny({ type: "url", url: "/media.mkv" }, opts.signal);
      } catch (err) {
        if (!(err instanceof DOMException && err.name === "AbortError")) throw err;
      }
    } else {
      opts.onDirect(opts.streamUrl);
    }
  },
}));

vi.mock("@/lib/mediabunny", () => ({
  hasWebCodecsSupport: () => true,
  hasMediaSourceSupport: () => true,
  isHlsPlaylistUrl: () => false,
  probeMedia: async () => ({ needsConversion: true, duration: 60 }),
  StreamingPlayer: class {
    state?: (typeof playback.pipelines)[number];
    async attach(video: HTMLVideoElement, start: number, opts: { signal: AbortSignal }) {
      this.state = { start, signal: opts.signal, disposed: false };
      playback.pipelines.push(this.state);
      video.src = "blob:remux";
    }
    dispose() {
      if (this.state) this.state.disposed = true;
    }
  },
}));

function item(overrides: Partial<ContinueWatchingItem> = {}): ContinueWatchingItem {
  return {
    file_id: "file-alpha",
    media_kind: "movie",
    media_id: "media-alpha",
    title: "Alpha",
    poster_media_id: "poster-alpha",
    position_ms: 20_000,
    duration_ms: 3_600_000,
    updated_at: "2026-10-16T00:00:00Z",
    year: null,
    show_id: null,
    season_number: null,
    episode_number: null,
    ...overrides,
  };
}

const alpha = item();
const beta = item({
  file_id: "file-beta",
  media_id: "media-beta",
  title: "Beta",
  poster_media_id: "poster-beta",
  position_ms: 5_000,
});

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

function renderRow() {
  const client = createClient();
  const view = render(
    <QueryClientProvider client={client}>
      <ContinueWatchingRow />
      <Toaster />
    </QueryClientProvider>,
  );
  return { client, ...view };
}

function publish(client: QueryClient, items: ContinueWatchingItem[]) {
  catalog.items = items;
  catalog.error = null;
  act(() => {
    client.setQueryData(["playback", "continue"], items);
  });
}

async function play(name: string) {
  const pipelinesBefore = playback.pipelines.length;
  fireEvent.click(await screen.findByRole("button", { name }));
  await waitFor(() => expect(document.querySelector("video")).not.toBeNull());
  if (playback.remux) {
    await waitFor(() => expect(playback.pipelines.length).toBeGreaterThan(pipelinesBefore));
  }
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return document.querySelector("video")!;
}

let api: ReturnType<typeof stubApiFetch>;

beforeEach(() => {
  playback.remux = true;
  playback.pipelines = [];
  features.continue_watching = true;
  features.streaming = true;
  features.watchlists = false;
  catalog.error = null;
  catalog.items = [alpha, beta];
  api = stubApiFetch({
    "GET /api/v1/playback/continue": () =>
      catalog.error ? { status: 500, body: catalog.error } : { status: 200, body: catalog.items },
  });
  vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => setTimeout(() => fn(0), 0));
  vi.stubGlobal("cancelAnimationFrame", clearTimeout);
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("active Continue Watching session", () => {
  it("keeps the pipeline when the playing item leaves the list", async () => {
    const { client } = renderRow();
    await play("Play Alpha");
    const pipeline = playback.pipelines[0];
    publish(client, [beta]);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    expect(screen.getByRole("button", { name: "Play Beta", hidden: true })).toBeTruthy();
    expect(pipeline.disposed).toBe(false);
    expect(playback.pipelines).toHaveLength(1);
    expect(document.querySelector("video")).not.toBeNull();
  });

  it("keeps the pipeline when the list becomes empty", async () => {
    const { client } = renderRow();
    await play("Play Alpha");
    const pipeline = playback.pipelines[0];
    publish(client, []);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    expect(pipeline.disposed).toBe(false);
    expect(document.querySelector("video")).not.toBeNull();
  });

  it("keeps the pipeline when a refetch fails and the list returns", async () => {
    const { client } = renderRow();
    await play("Play Alpha");
    const pipeline = playback.pipelines[0];
    catalog.error = { detail: "unavailable" };
    await act(async () => {
      await client.refetchQueries({ queryKey: ["playback", "continue"] }).catch(() => undefined);
    });
    expect(await screen.findByRole("alert", { hidden: true })).toBeTruthy();
    expect(pipeline.disposed).toBe(false);

    catalog.error = null;
    catalog.items = [alpha, beta];
    fireEvent.click(screen.getByRole("button", { name: "Retry", hidden: true }));
    expect(await screen.findByRole("button", { name: "Play Alpha", hidden: true })).toBeTruthy();
    expect(pipeline.disposed).toBe(false);
    expect(playback.pipelines).toHaveLength(1);
  });

  it("keeps the pipeline when the list order changes", async () => {
    const { client } = renderRow();
    await play("Play Alpha");
    const pipeline = playback.pipelines[0];
    publish(client, [beta, alpha]);
    await waitFor(() => {
      const names = screen
        .getAllByRole("button", { name: /^Play /, hidden: true })
        .map((button) => button.getAttribute("aria-label"));
      expect(names).toEqual(["Play Beta", "Play Alpha"]);
    });
    expect(pipeline.disposed).toBe(false);
    expect(pipeline.start).toBe(20);
    expect(playback.pipelines).toHaveLength(1);
  });

  it("seeks the resume position captured at launch", async () => {
    const { client } = renderRow();
    const video = await play("Play Alpha");
    expect(playback.pipelines[0].start).toBe(20);
    publish(client, [{ ...alpha, title: "Alpha Prime", position_ms: 80_000 }, beta]);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Play Alpha Prime", hidden: true })).toBeTruthy(),
    );
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(20);
  });

  it("disposes on close and starts a fresh pipeline on the next open", async () => {
    renderRow();
    await play("Play Alpha");
    const first = playback.pipelines[0];
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(first.disposed).toBe(true));
    await waitFor(() => expect(document.querySelector("video")).toBeNull());
    await play("Play Alpha");
    expect(playback.pipelines).toHaveLength(2);
    expect(playback.pipelines[1].disposed).toBe(false);
    expect(playback.pipelines[1]).not.toBe(first);
  });

  it("keeps the pipeline when the feature flag turns off", async () => {
    const client = createClient();
    const view = render(
      <QueryClientProvider client={client}>
        <ContinueWatchingRow />
      </QueryClientProvider>,
    );
    await play("Play Alpha");
    const pipeline = playback.pipelines[0];
    features.continue_watching = false;
    view.rerender(
      <QueryClientProvider client={client}>
        <ContinueWatchingRow />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    expect(pipeline.disposed).toBe(false);
    expect(document.querySelector("video")).not.toBeNull();
  });

  it("keeps native playback mounted when the list becomes empty", async () => {
    playback.remux = false;
    const { client } = renderRow();
    const video = await play("Play Alpha");
    publish(client, []);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    expect(document.querySelector("video")).toBe(video);
    expect(playback.pipelines).toHaveLength(0);
  });

  it("keeps the fallback pipeline when the list becomes empty", async () => {
    playback.remux = false;
    const { client } = renderRow();
    const video = await play("Play Alpha");
    fireEvent.error(video);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    const pipeline = playback.pipelines[0];
    publish(client, []);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    expect(pipeline.disposed).toBe(false);
    expect(document.querySelector("video")).not.toBeNull();
  });
});

describe("Continue Watching watched action", () => {
  const WATCHED = "PUT /api/v1/playback/watched";

  function deferred() {
    let resolve!: (reply: ApiReply) => void;
    const promise = new Promise<ApiReply>((r) => (resolve = r));
    return { promise, resolve };
  }

  async function markWatched(title: string) {
    const card = (await screen.findByRole("button", { name: `Play ${title}` })).parentElement!;
    fireEvent.mouseDown(within(card).getByRole("button", { name: "More actions" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Mark watched" }));
  }

  beforeEach(() => {
    features.watchlists = true;
  });

  it("clears progress and marks watched in one request, then the item stays gone", async () => {
    api.routes[WATCHED] = () => {
      catalog.items = catalog.items.filter((entry) => entry.file_id !== alpha.file_id);
      return {
        body: {
          media_kind: "movie",
          media_id: alpha.media_id,
          watched: true,
          play_count: 1,
          source: "manual",
          watched_at: "2026-11-22T00:00:00Z",
        },
      };
    };
    const { client } = renderRow();
    await markWatched("Alpha");

    expect(await screen.findByText("Marked as watched")).toBeTruthy();
    await act(async () => {
      await client.refetchQueries({ queryKey: ["playback", "continue"] });
    });
    expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull();
    expect(screen.getByRole("button", { name: "Play Beta" })).toBeTruthy();
    expect(api.calls.filter((call) => call.method !== "GET")).toEqual([
      expect.objectContaining({
        method: "PUT",
        path: "/api/v1/playback/watched",
        body: {
          media_kind: "movie",
          media_id: alpha.media_id,
          watched: true,
          clear_progress_file_id: alpha.file_id,
        },
      }),
    ]);
  });

  it("restores the item when the request fails and a refetch still shows it", async () => {
    const reply = deferred();
    api.routes[WATCHED] = () => reply.promise;
    const { client } = renderRow();
    await markWatched("Alpha");

    await waitFor(() => expect(screen.queryByRole("button", { name: "Play Alpha" })).toBeNull());
    reply.resolve({ status: 500, body: { detail: "write failed" } });

    expect(await screen.findByText("Failed to update watched status")).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Play Alpha" })).toBeTruthy();
    await act(async () => {
      await client.refetchQueries({ queryKey: ["playback", "continue"] });
    });
    expect(screen.getByRole("button", { name: "Play Alpha" })).toBeTruthy();
    expect(api.calls.filter((call) => call.method !== "GET")).toHaveLength(1);
    expect(api.callsTo(WATCHED)).toHaveLength(1);
  });
});
