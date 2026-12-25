import { Input } from "mediabunny";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  buildSourceBufferMime,
  isHlsPlaylistUrl,
  probeMedia,
  hasMediaSourceSupport,
  hasWebCodecsSupport,
  StreamingPlayer,
} from "@/lib/mediabunny";

describe("SourceBuffer MIME", () => {
  it("includes both tracks", () => {
    expect(buildSourceBufferMime("avc1.42E01E", true)).toBe(
      'video/mp4; codecs="avc1.42E01E, mp4a.40.2"',
    );
  });
  it("omits absent audio", () => {
    expect(buildSourceBufferMime("avc1.42E01E", false)).toBe('video/mp4; codecs="avc1.42E01E"');
  });
  it("supports audio only", () => {
    expect(buildSourceBufferMime(null, true)).toBe('video/mp4; codecs="mp4a.40.2"');
  });
});

describe("HLS playlist URLs", () => {
  it.each([
    ["/a/b.m3u8", true],
    ["/a/b.M3U8?x=1", true],
    ["/a/b.mp4", false],
    ["/m3u8/file.mkv", false],
  ])("classifies %s", (url, expected) => {
    expect(isHlsPlaylistUrl(url)).toBe(expected);
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("player failure cleanup", () => {
  it("disposes the input when a probe fails", async () => {
    vi.spyOn(Input.prototype, "getFormat").mockRejectedValue(new Error("broken probe"));
    const dispose = vi.spyOn(Input.prototype, Symbol.dispose);
    await expect(probeMedia({ type: "blob", blob: new Blob([]) })).rejects.toThrow("broken probe");
    expect(dispose).toHaveBeenCalledOnce();
  });

  function failingPlayer() {
    vi.useFakeTimers();
    vi.stubGlobal("ManagedMediaSource", undefined);
    vi.stubGlobal("MediaSource", class extends EventTarget {});
    const player = new StreamingPlayer({ type: "blob", blob: new Blob([]) });
    // Inject a throwing SourceBuffer to exercise the queue without a browser decoder.
    const queue = player as unknown as {
      sourceBuffer: { updating: boolean; appendBuffer: (chunk: Uint8Array) => void };
      appendQueue: Uint8Array[];
      flushQueue: () => void;
    };
    let attempts = 0;
    queue.sourceBuffer = {
      updating: false,
      appendBuffer: () => {
        attempts++;
        throw new Error("append failed");
      },
    };
    queue.appendQueue = [new Uint8Array([1])];
    return { player, queue, attempts: () => attempts };
  }

  it("retries the same chunk twice then stops with a fatal error", () => {
    const { player, queue, attempts } = failingPlayer();
    let failure: unknown = null;
    player.onFatalError = (err) => {
      failure = err;
    };
    queue.flushQueue();
    vi.advanceTimersByTime(500);
    expect(attempts()).toBe(3);
    expect(failure).toEqual(new Error("append failed"));
    expect(queue.appendQueue).toEqual([new Uint8Array([1])]);
    queue.flushQueue();
    expect(attempts()).toBe(3);
    player.dispose();
  });

  it("keeps a chunk when the buffer is full and nothing can be removed", () => {
    const { player, queue } = failingPlayer();
    let room = false;
    const appended: number[] = [];
    queue.sourceBuffer.appendBuffer = (chunk) => {
      if (!room) throw new DOMException("full", "QuotaExceededError");
      appended.push(chunk[0]);
    };
    queue.flushQueue();
    vi.advanceTimersByTime(5000);
    expect(queue.appendQueue).toEqual([new Uint8Array([1])]);
    room = true;
    vi.advanceTimersByTime(1000);
    expect(appended).toEqual([1]);
    player.dispose();
  });

  it("does not retry after disposal", () => {
    const { player, queue, attempts } = failingPlayer();
    queue.flushQueue();
    player.dispose();
    vi.advanceTimersByTime(500);
    expect(attempts()).toBe(1);
    expect(player.onFatalError).toBeNull();
  });
});

describe("capability probes", () => {
  it.each([
    [true, false],
    [false, true],
    [false, false],
  ])("checks MSE at call time: managed=%s standard=%s", (managed, standard) => {
    vi.stubGlobal("ManagedMediaSource", managed ? class extends EventTarget {} : undefined);
    vi.stubGlobal("MediaSource", standard ? class extends EventTarget {} : undefined);
    expect(hasMediaSourceSupport()).toBe(managed || standard);
  });
  it("prefers ManagedMediaSource", () => {
    let managedCount = 0;
    let standardCount = 0;
    vi.stubGlobal(
      "ManagedMediaSource",
      class extends EventTarget {
        constructor() {
          super();
          managedCount++;
        }
      },
    );
    vi.stubGlobal(
      "MediaSource",
      class extends EventTarget {
        constructor() {
          super();
          standardCount++;
        }
      },
    );
    const player = new StreamingPlayer({ type: "blob", blob: new Blob([]) });
    expect(managedCount).toBe(1);
    expect(standardCount).toBe(0);
    player.dispose();
  });
  it("rejects construction without MSE", () => {
    vi.stubGlobal("ManagedMediaSource", undefined);
    vi.stubGlobal("MediaSource", undefined);
    expect(() => new StreamingPlayer({ type: "blob", blob: new Blob([]) })).toThrow(
      "MediaSource is not supported in this browser",
    );
  });
  it.each([
    [true, true, true],
    [true, true, false],
    [true, false, true],
    [false, true, true],
  ])("requires WebCodecs: video=%s audio=%s audio encoder=%s", (video, audio, encoder) => {
    vi.stubGlobal("VideoDecoder", video ? class {} : undefined);
    vi.stubGlobal("AudioDecoder", audio ? class {} : undefined);
    vi.stubGlobal("AudioEncoder", encoder ? class {} : undefined);
    expect(hasWebCodecsSupport()).toBe(video && audio && encoder);
  });
});

describe("attach lifecycle", () => {
  it("times out without installing seeking on the video", async () => {
    vi.useFakeTimers();
    vi.stubGlobal("ManagedMediaSource", undefined);
    vi.stubGlobal("MediaSource", class extends EventTarget {});
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:fake");
    const player = new StreamingPlayer({ type: "blob", blob: new Blob([]) });
    const video = { src: "", addEventListener: vi.fn(), removeEventListener: vi.fn() };
    const done = player.attach(video as unknown as HTMLVideoElement, 0, { openTimeoutMs: 50 });
    const result = expect(done).rejects.toThrow("The browser did not open the media pipeline");
    await vi.advanceTimersByTimeAsync(50);
    await result;
    expect(video.addEventListener).not.toHaveBeenCalled();
    player.dispose();
    player.dispose();
  });
  it("does not finish attach after disposal during track discovery", async () => {
    const mediaSources: EventTarget[] = [];
    vi.stubGlobal("ManagedMediaSource", undefined);
    vi.stubGlobal(
      "MediaSource",
      class extends EventTarget {
        constructor() {
          super();
          mediaSources.push(this);
        }
      },
    );
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:fake");
    let release!: (tracks: never[]) => void;
    vi.spyOn(Input.prototype, "getVideoTracks").mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      }),
    );
    vi.spyOn(Input.prototype, "getAudioTracks").mockResolvedValue([]);
    const player = new StreamingPlayer({ type: "blob", blob: new Blob([]) });
    const video = { src: "", addEventListener: vi.fn(), removeEventListener: vi.fn() };
    const done = player.attach(video as unknown as HTMLVideoElement);
    const result = expect(done).rejects.toMatchObject({ name: "AbortError" });
    mediaSources[0].dispatchEvent(new Event("sourceopen"));
    await Promise.resolve();
    player.dispose();
    release([]);
    await result;
    expect(video.addEventListener).not.toHaveBeenCalled();
  });
});
