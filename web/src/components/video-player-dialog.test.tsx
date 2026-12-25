// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { VideoPlayerDialog } from "./video-player-dialog";

const playback = vi.hoisted(() => ({
  remux: true,
  pending: false,
  finish: () => {},
  created: 0,
  reporter: { flush: vi.fn(), report: vi.fn() },
  pipelines: [] as { start: number; signal: AbortSignal; disposed: boolean }[],
}));
vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({ downloads: false }),
}));
vi.mock("@/hooks/use-playback-progress", () => ({
  usePlaybackProgress: () => ({
    initialProgress: null,
    reporter: playback.reporter,
  }),
}));
vi.mock("@/lib/video-player-subtitles", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  runPlaybackLoad: async (opts: {
    signal: AbortSignal;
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
      opts.onDirect("/api/v1/streams/movies/movie?file_id=file");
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
    constructor() {
      playback.created += 1;
    }
    async attach(video: HTMLVideoElement, start: number, opts: { signal: AbortSignal }) {
      this.state = { start, signal: opts.signal, disposed: false };
      playback.pipelines.push(this.state);
      video.src = "blob:remux";
      if (playback.pending) {
        await new Promise<void>((resolve, reject) => {
          playback.finish = resolve;
          opts.signal.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          );
        });
      }
    }
    dispose() {
      if (this.state) this.state.disposed = true;
    }
  },
}));

beforeEach(() => {
  playback.remux = true;
  playback.pending = false;
  playback.created = 0;
  playback.pipelines = [];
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

async function open(resumeFromMs: number | undefined = 20_000) {
  const view = render(
    <VideoPlayerDialog
      mediaType="movie"
      mediaId="movie"
      fileId="file"
      title="Resume test"
      resumeFromMs={resumeFromMs}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: /^Play$/ }));
  await waitFor(() => expect(view.container.ownerDocument.querySelector("video")).not.toBeNull());
  const video = view.container.ownerDocument.querySelector("video")!;
  if (playback.remux) await waitFor(() => expect(playback.pipelines).toHaveLength(1));
  // attach completion precedes the real browser metadata event.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  return { ...view, video };
}

describe("per-pipeline resume", () => {
  it("seeks the remux element at metadata, not just the packet reader", async () => {
    const { video } = await open();
    expect(playback.pipelines[0].start).toBe(20);
    expect(video.currentTime).toBe(0);
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(20);
    video.currentTime = 32;
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(32);
  });

  it("reapplies the native resume once when fallback installs a new element", async () => {
    playback.remux = false;
    const { video } = await open();
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(20);
    fireEvent.error(video);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    const replacement = document.querySelector("video")!;
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(replacement.currentTime).toBe(0);
    fireEvent.loadedMetadata(replacement);
    expect(replacement.currentTime).toBe(20);
    replacement.currentTime = 35;
    fireEvent.loadedMetadata(replacement);
    expect(replacement.currentTime).toBe(35);
  });

  it("loads the subtitles again when the fallback replaces the load", async () => {
    playback.remux = false;
    const api = stubApiFetch({
      "GET /api/v1/subtitles/movies/movie/files": () => ({ body: [{ language: "en" }] }),
      "GET /api/v1/streams/subtitles/movies/movie/en": () => new Response("WEBVTT\n"),
    });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:subtitle");
    const { video } = await open();
    expect(api.calls).toHaveLength(0);
    fireEvent.error(video);
    await waitFor(() =>
      expect(document.querySelector('track[srclang="en"]')?.getAttribute("label")).toBe("English"),
    );
  });

  it("asks the server for a copy when the browser cannot play the file", async () => {
    playback.remux = false;
    const api = stubApiFetch({
      "GET /api/v1/subtitles/movies/movie/files": () => ({ body: [] }),
      "GET /api/v1/streams/movies/movie/probe": () => ({
        body: { direct_play: true, container: "mp4", transcode_started: true },
      }),
    });
    const { video } = await open();
    fireEvent.error(video);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    fireEvent.error(document.querySelector("video")!);
    await screen.findByText(/The server now makes a copy that it can play/);
    expect(api.callsTo("GET /api/v1/streams/movies/movie/probe")[0].query.get("needs_copy")).toBe(
      "true",
    );
  });

  it("plays the copy of the server when one exists", async () => {
    playback.remux = false;
    stubApiFetch({
      "GET /api/v1/subtitles/movies/movie/files": () => ({ body: [] }),
      "GET /api/v1/streams/movies/movie/probe": () => ({
        body: { direct_play: true, container: "mp4", hls_playlist_url: "/hls/index.m3u8" },
      }),
    });
    const { video } = await open();
    fireEvent.error(video);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    fireEvent.error(document.querySelector("video")!);
    await waitFor(() => expect(playback.pipelines).toHaveLength(2));
    fireEvent.error(document.querySelector("video")!);
    await screen.findByText("This browser cannot play this file.");
  });

  it("saves the position when the page becomes hidden", async () => {
    const { video } = await open();
    video.currentTime = 42;
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    try {
      document.dispatchEvent(new Event("visibilitychange"));
    } finally {
      Reflect.deleteProperty(document, "visibilityState");
    }
    expect(playback.reporter.report).toHaveBeenLastCalledWith(42_000, video.duration * 1000);
    expect(playback.reporter.flush).toHaveBeenLastCalledWith("hidden");
  });

  it("keeps a native user's later seek after repeated metadata", async () => {
    playback.remux = false;
    const { video } = await open();
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(20);
    video.currentTime = 40;
    fireEvent.loadedMetadata(video);
    expect(video.currentTime).toBe(40);
  });

  it("aborts and disposes a pending pipeline when closed", async () => {
    playback.pending = true;
    await open();
    fireEvent.keyDown(document.activeElement!, { key: "Escape", code: "Escape" });
    await waitFor(() => expect(playback.pipelines[0].signal.aborted).toBe(true));
    expect(playback.pipelines[0].disposed).toBe(true);
    await waitFor(() => expect(document.querySelector("video")).toBeNull());
  });

  it("disposes the pipeline from the close button and starts a fresh one", async () => {
    await open();
    const first = playback.pipelines[0];
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(first.disposed).toBe(true));
    await waitFor(() => expect(document.querySelector("video")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: /^Play$/ }));
    await waitFor(() => expect(playback.pipelines).toHaveLength(2));
    expect(playback.pipelines[1].disposed).toBe(false);
    expect(playback.pipelines[1]).not.toBe(first);
  });
});

function dialogProps(resumeFromMs: number | undefined = 20_000) {
  return {
    mediaType: "movie" as const,
    mediaId: "movie",
    fileId: "file",
    title: "Resume test",
    resumeFromMs,
  };
}

describe("controlled session lifetime", () => {
  it("starts playback when a controlled dialog mounts open", async () => {
    render(<VideoPlayerDialog {...dialogProps()} open onOpenChange={() => {}} />);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    expect(playback.pipelines[0].disposed).toBe(false);
    expect(playback.pipelines[0].start).toBe(20);
  });

  it("disposes playback when the controller closes it from outside", async () => {
    function Harness({ open }: { open: boolean }) {
      return <VideoPlayerDialog {...dialogProps()} open={open} onOpenChange={() => {}} />;
    }
    const view = render(<Harness open />);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    view.rerender(<Harness open={false} />);
    await waitFor(() => expect(playback.pipelines[0].disposed).toBe(true));
    await waitFor(() => expect(document.querySelector("video")).toBeNull());
  });

  it("starts a new pipeline when a controlled dialog opens again", async () => {
    function Harness() {
      const [open, setOpen] = React.useState(true);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Open again
          </button>
          <VideoPlayerDialog {...dialogProps()} open={open} onOpenChange={setOpen} />
        </>
      );
    }
    render(<Harness />);
    await waitFor(() => expect(playback.pipelines).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() => expect(playback.pipelines[0].disposed).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Open again" }));
    await waitFor(() => expect(playback.pipelines).toHaveLength(2));
    expect(playback.pipelines[1].disposed).toBe(false);
    expect(playback.pipelines[1]).not.toBe(playback.pipelines[0]);
  });

  it("does not start playback when closed before the deferred frames run", async () => {
    const frames = new Map<number, FrameRequestCallback>();
    let seq = 1;
    vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => {
      const id = seq++;
      frames.set(id, fn);
      return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (id: number) => {
      frames.delete(id);
    });

    render(<VideoPlayerDialog {...dialogProps()} />);
    fireEvent.click(screen.getByRole("button", { name: /^Play$/ }));
    expect(playback.pipelines).toHaveLength(0);
    expect(frames.size).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await act(async () => {
      for (let i = 0; i < 8 && frames.size > 0; i += 1) {
        const batch = [...frames.values()];
        frames.clear();
        for (const fn of batch) fn(0);
      }
    });
    expect(playback.created).toBe(0);
    expect(playback.pipelines).toHaveLength(0);
  });

  it("keeps a single live pipeline under Strict Mode", async () => {
    render(
      <React.StrictMode>
        <VideoPlayerDialog {...dialogProps()} open onOpenChange={() => {}} />
      </React.StrictMode>,
    );
    await waitFor(() =>
      expect(playback.pipelines.some((pipeline) => !pipeline.disposed)).toBe(true),
    );
    expect(playback.pipelines.filter((pipeline) => !pipeline.disposed)).toHaveLength(1);
  });
});
