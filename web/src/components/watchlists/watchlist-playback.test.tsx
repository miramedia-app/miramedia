// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";

import type {
  WatchlistDetail as WatchlistDetailModel,
  WatchlistItemView,
  WatchlistNextEpisode,
} from "@/lib/api/gen/models";
import type { UpNextItem } from "@/lib/api/gen/models/upNextItem";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { watchlistKeys, watchNextQueryKey } from "@/hooks/use-watchlists";

type ProgressPut = {
  file_id: string;
  media_kind: string;
  position_ms: number;
  duration_ms: number;
};

const FILE_A = "file-a";
const FILE_B = "file-b";
const MEDIA_A = "media-a";
const MEDIA_B = "media-b";
const LIST_ID = "list-1";
const DURATION_SEC = 3_600;
const DURATION_MS = DURATION_SEC * 1_000;

const playback = vi.hoisted(() => ({
  remux: true,
  pipelines: [] as { start: number; signal: AbortSignal; disposed: boolean }[],
}));

const features = vi.hoisted(() => ({
  streaming: true,
  downloads: true,
  usenet: true,
  watch_next: true,
  watch_next_include_specials: false,
  watchlists: true,
  custom_lists: true,
  featuresError: false,
}));

const net = vi.hoisted(() => ({
  puts: [] as ProgressPut[],
  gets: [] as string[],
  detail: null as WatchlistDetailModel | null,
  detailError: null as unknown,
  detailBlock: null as Promise<void> | null,
  nextItems: [] as UpNextItem[],
  nextError: null as unknown,
  nextBlock: null as Promise<void> | null,
}));

let api: ReturnType<typeof stubApiFetch>;

const gates = vi.hoisted(() => ({
  releaseDetail: null as (() => void) | null,
  releaseNext: null as (() => void) | null,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: () => undefined, push: () => undefined, prefetch: () => undefined }),
  usePathname: () => "/dashboard/watchlists/list-1",
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={typeof href === "string" ? href : "#"} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("sonner", () => ({
  toast: { success: () => undefined, error: () => undefined },
}));

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({
    streaming: features.streaming,
    downloads: features.downloads,
    usenet: features.usenet,
    watch_next: features.watch_next,
    watch_next_include_specials: features.watch_next_include_specials,
    watchlists: features.watchlists,
    custom_lists: features.custom_lists,
    ready: true,
  }),
  useFeaturesStatus: () => ({
    isPending: false,
    isError: features.featuresError,
  }),
}));

vi.mock("@/lib/api/gen/endpoints/watchlists/watchlists", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/gen/endpoints/watchlists/watchlists")>()),
  getWatchlist: async () => {
    net.gets.push("/api/v1/watchlists/{watchlist_id}");
    if (net.detailBlock) await net.detailBlock;
    if (net.detailError) throw net.detailError;
    return net.detail;
  },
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

import { WatchlistDetail } from "./watchlist-detail";
import { WatchNextDetail } from "./watch-next-detail";

function nextEpisode(
  fileId: string,
  mediaId: string,
  title: string,
  episodeNumber: number,
  positionMs = 20_000,
): WatchlistNextEpisode {
  return {
    file_id: fileId,
    media_id: mediaId,
    season_number: 1,
    episode_number: episodeNumber,
    episode_title: title,
    title,
    watched: false,
    position_ms: positionMs,
    duration_ms: DURATION_MS,
  };
}

function showItem(id: string, title: string, episode: WatchlistNextEpisode): WatchlistItemView {
  return {
    id,
    position: 0,
    media_kind: "show",
    media_id: id,
    title,
    poster_media_id: `${id}-poster`,
    watched: false,
    year: null,
    file_id: null,
    position_ms: null,
    duration_ms: null,
    show_id: null,
    season_number: null,
    episode_number: null,
    show_status: null,
    watched_at: null,
    next_episode: episode,
  };
}

function detailOf(items: WatchlistItemView[]): WatchlistDetailModel {
  return {
    id: LIST_ID,
    name: "Custom",
    description: null,
    items: items.map((item, position) => ({ ...item, position })),
    created_at: "2026-10-16T00:00:00Z",
    updated_at: "2026-10-16T00:00:00Z",
  };
}

function upNextItem(
  fileId: string,
  mediaId: string,
  showId: string,
  showName: string,
  title: string,
  positionMs = 20_000,
): UpNextItem {
  return {
    file_id: fileId,
    media_kind: "episode",
    media_id: mediaId,
    show_id: showId,
    show_name: showName,
    season_number: 1,
    episode_number: title === "Episode A" ? 1 : 2,
    episode_title: title,
    title,
    poster_media_id: `${mediaId}-poster`,
    watched: false,
    position_ms: positionMs,
    duration_ms: DURATION_MS,
    activity_at: "2026-10-16T00:00:00Z",
    started: true,
    watched_percent: 40,
  };
}

const episodeA = nextEpisode(FILE_A, MEDIA_A, "Episode A", 1);
const episodeB = nextEpisode(FILE_B, MEDIA_B, "Episode B", 2, 80_000);
const episodeNext = nextEpisode(FILE_B, "media-next", "Episode Next", 3, 80_000);
const showA = showItem("show-a", "Show A", episodeA);
const showB = showItem("show-b", "Show B", episodeB);
const nextA = upNextItem(FILE_A, MEDIA_A, "show-a", "Show A", "Episode A");
const nextB = upNextItem(FILE_B, MEDIA_B, "show-b", "Show B", "Episode B", 80_000);
const nextATargetsB = upNextItem(FILE_B, "media-a-next", "show-a", "Show A", "Episode B", 80_000);

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

function renderWith(client: QueryClient, ui: ReactElement) {
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function publishDetail(client: QueryClient, items: WatchlistItemView[]) {
  const next = detailOf(items);
  net.detail = next;
  net.detailError = null;
  act(() => {
    client.setQueryData(watchlistKeys.detail(LIST_ID), next);
  });
  const stored = client.getQueryData<WatchlistDetailModel>(watchlistKeys.detail(LIST_ID));
  if (stored?.items.length !== items.length) {
    throw new Error(`detail cache missed items=${items.length} stored=${stored?.items.length}`);
  }
}

function publishNext(client: QueryClient, items: UpNextItem[]) {
  net.nextItems = items;
  net.nextError = null;
  const queries = client.getQueryCache().findAll({ queryKey: [...watchNextQueryKey] });
  if (queries.length === 0) throw new Error("watch next query missing");
  act(() => {
    for (const query of queries) client.setQueryData(query.queryKey, items);
  });
}

function rowFor(title: string): HTMLElement {
  const row = screen
    .getAllByText(title)
    .map((node) => node.closest("li"))
    .find((node): node is HTMLLIElement => node instanceof HTMLLIElement);
  if (!row) throw new Error(`missing row ${title}`);
  return row;
}

async function waitForRowText(showTitle: string, text: string) {
  await waitFor(() => {
    expect(rowFor(showTitle).textContent).toContain(text);
  });
}

async function waitForText(text: string) {
  await waitFor(() => {
    expect(screen.getByText(text)).toBeTruthy();
  });
}

async function waitForGone(text: string) {
  await waitFor(() => {
    expect(screen.queryByText(text)).toBeNull();
  });
}

const PLAY_NAME = /^(Play|Resume)$/;

async function playRow(title: string) {
  await screen.findByText(title);
  const pipelinesBefore = playback.pipelines.length;
  const button = await within(rowFor(title)).findByRole("button", {
    name: PLAY_NAME,
    hidden: true,
  });
  fireEvent.click(button);
  await waitFor(() => expect(document.querySelector("video")).not.toBeNull());
  if (playback.remux) {
    await waitFor(() => expect(playback.pipelines.length).toBeGreaterThan(pipelinesBefore));
  }
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return document.querySelector("video")!;
}

function setClock(video: HTMLVideoElement, positionSec: number) {
  Object.defineProperty(video, "duration", {
    configurable: true,
    get: () => DURATION_SEC,
  });
  video.currentTime = positionSec;
}

async function sampleAt(video: HTMLVideoElement, positionSec: number) {
  setClock(video, positionSec);
  fireEvent.timeUpdate(video);
  await act(async () => {
    await Promise.resolve();
  });
}

function dialogTitle(): string | null {
  return (
    screen.queryByRole("dialog")?.querySelector("[data-slot='dialog-title']")?.textContent ?? null
  );
}

function putsFor(fileId: string) {
  return net.puts.filter((put) => put.file_id === fileId);
}

function getCount(url: string) {
  return net.gets.filter((entry) => entry === url).length;
}

function watchNextReads() {
  return api.callsTo("GET /api/v1/playback/watch-next").length;
}

function installApi() {
  api = stubApiFetch({
    "GET /api/v1/playback/progress": () => ({ body: null }),
    "GET /api/v1/playback/watch-next": async () => {
      if (net.nextBlock) await net.nextBlock;
      if (net.nextError) return { status: 500, body: net.nextError };
      return { body: net.nextItems };
    },
    "GET /api/v1/playback/continue": () => ({ body: [] }),
    "GET /api/v1/playback/watched": () => ({ body: [] }),
    "PUT /api/v1/playback/progress": ({ body }) => {
      net.puts.push({ ...(body as ProgressPut) });
      return { status: 204 };
    },
  });
}

function expectActiveFile(video: HTMLVideoElement, title: string) {
  expect(document.querySelector("video")).toBe(video);
  expect(playback.pipelines).toHaveLength(1);
  expect(playback.pipelines[0]?.disposed).toBe(false);
  expect(playback.pipelines[0]?.start).toBe(20);
  expect(dialogTitle()).toBe(title);
}

beforeEach(() => {
  playback.remux = true;
  playback.pipelines = [];
  features.streaming = true;
  features.downloads = true;
  features.watch_next = true;
  features.watch_next_include_specials = false;
  features.watchlists = true;
  features.custom_lists = true;
  features.featuresError = false;
  net.puts = [];
  net.gets = [];
  net.detailError = null;
  net.detailBlock = null;
  net.nextError = null;
  net.nextBlock = null;
  net.detail = detailOf([showA, showB]);
  net.nextItems = [nextA, nextB];
  gates.releaseDetail = null;
  gates.releaseNext = null;
  installApi();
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
  gates.releaseDetail?.();
  gates.releaseNext?.();
  cleanup();
  vi.unstubAllGlobals();
});

describe("custom watchlist playback session", () => {
  function renderList() {
    const client = createClient();
    const view = renderWith(client, <WatchlistDetail watchlistId={LIST_ID} />);
    return { client, ...view };
  }

  it("keeps file A when the show targets B and the source row then leaves", async () => {
    const { client } = renderList();
    const video = await playRow("Show A");
    const pipeline = playback.pipelines[0]!;

    publishDetail(client, [showItem("show-a", "Show A", episodeNext), showB]);
    await waitForRowText("Show A", "Episode Next");
    expectActiveFile(video, "Episode A");

    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
    expect(putsFor(FILE_A).find((put) => put.position_ms === 25_000)).toMatchObject({
      file_id: FILE_A,
      media_kind: "episode",
      duration_ms: DURATION_MS,
    });

    publishDetail(client, [showB]);
    await waitForGone("Show A");
    expect(pipeline.disposed).toBe(false);
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");

    setClock(video, 40);
    fireEvent.pause(video);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 40_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps file A for an empty list and for error and not-found results", async () => {
    const { client } = renderList();
    const video = await playRow("Show A");

    publishDetail(client, []);
    await waitForText("This list is empty");
    expectActiveFile(video, "Episode A");

    net.detailError = { detail: "unavailable" };
    await act(async () => {
      await client
        .refetchQueries({ queryKey: watchlistKeys.detail(LIST_ID) })
        .catch(() => undefined);
    });
    expect(await screen.findByRole("alert", { hidden: true })).toBeTruthy();
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");

    net.detailError = { status: 404 };
    await act(async () => {
      await client
        .refetchQueries({ queryKey: watchlistKeys.detail(LIST_ID) })
        .catch(() => undefined);
    });
    await waitForText("Watchlist not found");
    expect(document.querySelector("video")).toBe(video);

    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps file A while the watchlist reloads", async () => {
    const { client } = renderList();
    const video = await playRow("Show A");
    let release!: () => void;
    net.detailBlock = new Promise<void>((resolve) => {
      release = resolve;
      gates.releaseDetail = resolve;
    });
    const reset = client.resetQueries({ queryKey: watchlistKeys.detail(LIST_ID) });
    await waitFor(() => expect(document.querySelector("[aria-busy='true']")).not.toBeNull());
    expect(document.querySelector("video")).toBe(video);
    expect(playback.pipelines[0]?.disposed).toBe(false);
    expect(dialogTitle()).toBe("Episode A");
    release();
    await reset;
  });

  it("sends a terminal sample for file A and refreshes the watchlist", async () => {
    const { client } = renderList();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 10_000)).toBe(true),
    );
    publishDetail(client, [showItem("show-a", "Show A", episodeNext), showB]);
    await waitForRowText("Show A", "Episode Next");
    const readsBefore = getCount("/api/v1/watchlists/{watchlist_id}");

    setClock(video, DURATION_SEC);
    fireEvent.ended(video);
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === DURATION_MS)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === DURATION_MS)).toMatchObject({
      file_id: FILE_A,
      media_kind: "episode",
      duration_ms: DURATION_MS,
    });
    await waitFor(() =>
      expect(getCount("/api/v1/watchlists/{watchlist_id}")).toBeGreaterThan(readsBefore),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
    expect(dialogTitle()).toBe("Episode A");
  });

  it("flushes a delayed sample for file A on close, then a later Play reports file B", async () => {
    const { client } = renderList();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    await sampleAt(video, 20);
    publishDetail(client, [showItem("show-a", "Show A", episodeNext), showB]);
    await waitForRowText("Show A", "Episode Next");
    expect(document.querySelector("video")).toBe(video);
    await sampleAt(video, 30);

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === 30_000)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === 30_000)?.file_id).toBe(FILE_A);
    await waitFor(() => expect(playback.pipelines[0]?.disposed).toBe(true));
    await waitFor(() => expect(document.querySelector("video")).toBeNull());

    const nextVideo = await playRow("Show B");
    expect(playback.pipelines).toHaveLength(2);
    expect(playback.pipelines[1]?.disposed).toBe(false);
    expect(playback.pipelines[1]?.start).toBe(80);
    expect(dialogTitle()).toBe("Episode B");
    await sampleAt(nextVideo, 12);
    await waitFor(() =>
      expect(putsFor(FILE_B).some((put) => put.position_ms === 12_000)).toBe(true),
    );
    expect(putsFor(FILE_A).every((put) => put.file_id === FILE_A)).toBe(true);
  });

  it("flushes a delayed sample for file A when the list unmounts after the show targets B", async () => {
    const { client, unmount } = renderList();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    publishDetail(client, [showItem("show-a", "Show A", episodeNext), showB]);
    await waitForRowText("Show A", "Episode Next");
    expect(document.querySelector("video")).toBe(video);
    await sampleAt(video, 30);

    unmount();
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === 30_000)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === 30_000)?.file_id).toBe(FILE_A);
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps the open pipeline when Play is clicked again for file A", async () => {
    renderList();
    const video = await playRow("Show A");
    const pipeline = playback.pipelines[0]!;
    fireEvent.click(
      within(rowFor("Show A")).getByRole("button", { name: PLAY_NAME, hidden: true }),
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(pipeline.disposed).toBe(false);
    expect(playback.pipelines).toHaveLength(1);
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");
  });

  it("keeps file A when streaming is turned off", async () => {
    const client = createClient();
    const view = renderWith(client, <WatchlistDetail watchlistId={LIST_ID} />);
    const video = await playRow("Show A");
    features.streaming = false;
    view.rerender(
      <QueryClientProvider client={client}>
        <WatchlistDetail watchlistId={LIST_ID} />
      </QueryClientProvider>,
    );
    await waitFor(() =>
      expect(
        within(rowFor("Show A")).queryByRole("button", { name: PLAY_NAME, hidden: true }),
      ).toBeNull(),
    );
    expect(document.querySelector("video")).toBe(video);
    expect(playback.pipelines[0]?.disposed).toBe(false);
    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });
});

describe("watch next playback session", () => {
  function renderNext() {
    const client = createClient();
    const view = renderWith(client, <WatchNextDetail />);
    return { client, ...view };
  }

  it("keeps file A when the episode row targets B and the list then becomes empty", async () => {
    const { client } = renderNext();
    const video = await playRow("Show A");
    const pipeline = playback.pipelines[0]!;

    publishNext(client, [nextATargetsB, nextB]);
    await waitForRowText("Show A", "Episode B");
    expectActiveFile(video, "Episode A");

    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);

    publishNext(client, []);
    await waitForText("Nothing queued yet");
    expect(pipeline.disposed).toBe(false);
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");

    setClock(video, 40);
    fireEvent.pause(video);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 40_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps file A when Watch Next fails to load", async () => {
    const { client } = renderNext();
    const video = await playRow("Show A");
    net.nextError = { detail: "unavailable" };
    await act(async () => {
      await client.refetchQueries({ queryKey: watchNextQueryKey }).catch(() => undefined);
    });
    expect(await screen.findByRole("alert", { hidden: true })).toBeTruthy();
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");
    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps file A while Watch Next reloads", async () => {
    const { client } = renderNext();
    const video = await playRow("Show A");
    let release!: () => void;
    net.nextBlock = new Promise<void>((resolve) => {
      release = resolve;
      gates.releaseNext = resolve;
    });
    const reset = client.resetQueries({ queryKey: watchNextQueryKey });
    await waitFor(() => expect(document.querySelector("[aria-busy='true']")).not.toBeNull());
    expect(document.querySelector("video")).toBe(video);
    expect(playback.pipelines[0]?.disposed).toBe(false);
    expect(dialogTitle()).toBe("Episode A");
    release();
    await reset;
  });

  it("sends a terminal sample for file A and refreshes Watch Next", async () => {
    const { client } = renderNext();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 10_000)).toBe(true),
    );
    publishNext(client, [nextATargetsB]);
    await waitForRowText("Show A", "Episode B");
    expect(document.querySelector("video")).toBe(video);
    expect(dialogTitle()).toBe("Episode A");
    const readsBefore = watchNextReads();

    setClock(video, DURATION_SEC);
    fireEvent.ended(video);
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === DURATION_MS)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === DURATION_MS)).toMatchObject({
      file_id: FILE_A,
      media_kind: "episode",
      duration_ms: DURATION_MS,
    });
    await waitFor(() => expect(watchNextReads()).toBeGreaterThan(readsBefore));
    expect(putsFor(FILE_B)).toHaveLength(0);
    expect(dialogTitle()).toBe("Episode A");
  });

  it("flushes a delayed sample for file A on close, then a later Play reports file B", async () => {
    const { client } = renderNext();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    await sampleAt(video, 20);
    publishNext(client, [nextATargetsB, nextB]);
    await waitForRowText("Show A", "Episode B");
    expect(document.querySelector("video")).toBe(video);
    await sampleAt(video, 30);

    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === 30_000)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === 30_000)?.file_id).toBe(FILE_A);
    await waitFor(() => expect(document.querySelector("video")).toBeNull());

    const nextVideo = await playRow("Show B");
    expect(dialogTitle()).toBe("Episode B");
    expect(playback.pipelines.at(-1)?.start).toBe(80);
    await sampleAt(nextVideo, 12);
    await waitFor(() =>
      expect(putsFor(FILE_B).some((put) => put.position_ms === 12_000)).toBe(true),
    );
  });

  it("flushes a delayed sample for file A when Watch Next unmounts after the row targets B", async () => {
    const { client, unmount } = renderNext();
    const video = await playRow("Show A");
    await sampleAt(video, 10);
    publishNext(client, [nextATargetsB]);
    await waitForRowText("Show A", "Episode B");
    expect(document.querySelector("video")).toBe(video);
    await sampleAt(video, 30);
    unmount();
    await waitFor(() => expect(net.puts.some((put) => put.position_ms === 30_000)).toBe(true));
    expect(net.puts.find((put) => put.position_ms === 30_000)?.file_id).toBe(FILE_A);
    expect(putsFor(FILE_B)).toHaveLength(0);
  });

  it("keeps file A when Watch Next is disabled", async () => {
    const client = createClient();
    const view = renderWith(client, <WatchNextDetail />);
    const video = await playRow("Show A");
    features.watch_next = false;
    view.rerender(
      <QueryClientProvider client={client}>
        <WatchNextDetail />
      </QueryClientProvider>,
    );
    await waitForText("Watch Next is disabled");
    expect(document.querySelector("video")).toBe(video);
    expect(playback.pipelines[0]?.disposed).toBe(false);
    await sampleAt(video, 25);
    await waitFor(() =>
      expect(putsFor(FILE_A).some((put) => put.position_ms === 25_000)).toBe(true),
    );
    expect(putsFor(FILE_B)).toHaveLength(0);
  });
});
