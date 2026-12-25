import { waitForEvent } from "@/lib/wait-for-event";
import {
  Input,
  Output,
  EncodedPacketSink,
  EncodedVideoPacketSource,
  AudioSampleSink,
  AudioSampleSource,
  BlobSource,
  UrlSource,
  StreamTarget,
  Mp4OutputFormat,
  Mp4InputFormat,
  MatroskaInputFormat,
  WebMInputFormat,
  MpegTsInputFormat,
  QuickTimeInputFormat,
  HLS_FORMATS,
  QUALITY_HIGH,
  type UrlSourceOptions,
  type StreamTargetChunk,
  type InputVideoTrack,
  type InputAudioTrack,
} from "mediabunny";
import { registerAc3Decoder } from "@mediabunny/ac3";

registerAc3Decoder();

const BROWSER_NATIVE_AUDIO = new Set(["aac", "opus", "mp3", "vorbis", "flac"]);

const FILE_INPUT_FORMATS = [
  new Mp4InputFormat(),
  new MatroskaInputFormat(),
  new WebMInputFormat(),
  new MpegTsInputFormat(),
  new QuickTimeInputFormat(),
];

/** Authenticated range reads against the MiraMedia API. */
const API_URL_SOURCE_OPTIONS: UrlSourceOptions = {
  requestInit: { credentials: "include" },
};

export type MediaStreamSource = { type: "blob"; blob: Blob } | { type: "url"; url: string };

export function isHlsPlaylistUrl(url: string): boolean {
  const path = url.split("?")[0]?.toLowerCase() ?? "";
  return path.endsWith(".m3u8");
}

/** MSE SourceBuffer type for the tracks we will actually append. */
export function buildSourceBufferMime(videoCodec: string | null, hasAudio: boolean): string {
  const parts: string[] = [];
  if (videoCodec) parts.push(videoCodec);
  if (hasAudio) parts.push("mp4a.40.2");
  return `video/mp4; codecs="${parts.join(", ")}"`;
}

function formatsForSource(source: MediaStreamSource) {
  if (source.type === "url" && isHlsPlaylistUrl(source.url)) {
    return HLS_FORMATS;
  }
  return FILE_INPUT_FORMATS;
}

function createInput(source: MediaStreamSource): Input {
  if (source.type === "blob") {
    return new Input({ source: new BlobSource(source.blob), formats: formatsForSource(source) });
  }
  return new Input({
    source: new UrlSource(source.url, API_URL_SOURCE_OPTIONS),
    formats: formatsForSource(source),
  });
}

export interface ProbeResult {
  needsConversion: boolean;
  audioCodec: string | null;
  videoCodec: string | null;
  duration: number;
}

export async function probeMedia(source: MediaStreamSource): Promise<ProbeResult> {
  const input = createInput(source);
  try {
    const format = await input.getFormat();
    const tracks = await input.getTracks();
    const duration = await input.computeDuration();

    let audioCodec: string | null = null;
    let videoCodec: string | null = null;
    let needsConversion = false;

    for (const track of tracks) {
      const codec = track.codec;
      if (track.type === "audio" && codec) {
        audioCodec = codec;
        if (!BROWSER_NATIVE_AUDIO.has(codec)) needsConversion = true;
      }
      if (track.type === "video" && codec) videoCodec = codec;
    }

    if (format instanceof MatroskaInputFormat) needsConversion = true;

    return { needsConversion, audioCodec, videoCodec, duration };
  } finally {
    input[Symbol.dispose]();
  }
}

// Generous on purpose: slow phones can take seconds to open MSE.
export const SOURCE_OPEN_TIMEOUT_MS = 30_000;

type MediaSourceCtor = { new (): MediaSource };

/**
 * Resolve the Media Source Extensions constructor. iPhone Safari (iOS 17.1+)
 * exposes only `ManagedMediaSource`, not `MediaSource`; using it directly is
 * what triggers "Can't find variable: MediaSource" on iPhone.
 */
function getMediaSourceCtor(): MediaSourceCtor | null {
  const g = globalThis as unknown as {
    ManagedMediaSource?: MediaSourceCtor;
    MediaSource?: MediaSourceCtor;
  };
  return g.ManagedMediaSource ?? g.MediaSource ?? null;
}

/** True when MSE playback is possible (standard or iOS ManagedMediaSource). */
export function hasMediaSourceSupport(): boolean {
  return getMediaSourceCtor() !== null;
}

/** Remux/transcode into fragmented MP4 for MSE (files, byte streams, and HLS). */
export class StreamingPlayer {
  private source: MediaStreamSource;
  private mediaSource: MediaSource;
  private sourceBuffer: SourceBuffer | null = null;
  private videoElement: HTMLVideoElement | null = null;
  private durationHint: number | undefined;

  private input: Input | null = null;
  private videoTrack: InputVideoTrack | null = null;
  private audioTrack: InputAudioTrack | null = null;

  private currentOutput: Output | null = null;
  private generation = 0;

  private appendQueue: Uint8Array[] = [];
  private appending = false;
  private appendFailures = 0;
  public onFatalError: ((err: unknown) => void) | null = null;
  private managedStreaming = true;
  private disposed = false;

  private suppressSeekHandler = false;
  private seekDebounce: ReturnType<typeof setTimeout> | null = null;
  private playbackStarted = false;

  public url: string;

  constructor(source: MediaStreamSource, durationHint?: number) {
    this.source = source;
    this.durationHint = durationHint;
    const Ctor = getMediaSourceCtor();
    if (!Ctor) {
      throw new Error("MediaSource is not supported in this browser");
    }
    this.mediaSource = new Ctor();
    this.url = "";
  }

  /** Wire MSE and begin remux; returns once the pipeline is ready to append. */
  async attach(
    videoElement: HTMLVideoElement,
    startTime = 0,
    opts: { signal?: AbortSignal; openTimeoutMs?: number } = {},
  ): Promise<void> {
    this.throwIfStopped(opts.signal);
    this.videoElement = videoElement;
    this.playbackStarted = false;
    this.input = createInput(this.source);

    // iOS ManagedMediaSource requires remote playback disabled before the
    // object URL is set, and only accepts appends while it is "streaming".
    if ("ManagedMediaSource" in globalThis) {
      this.managedStreaming = false;
      videoElement.disableRemotePlayback = true;
      this.mediaSource.addEventListener("startstreaming", () => {
        this.managedStreaming = true;
        this.flushQueue();
      });
      this.mediaSource.addEventListener("endstreaming", () => {
        this.managedStreaming = false;
      });
    }

    const opened = waitForEvent(this.mediaSource, "sourceopen", {
      signal: opts.signal,
      timeoutMs: opts.openTimeoutMs ?? SOURCE_OPEN_TIMEOUT_MS,
      timeoutMessage: "The browser did not open the media pipeline. Try Download File.",
    });
    this.url = URL.createObjectURL(this.mediaSource);
    videoElement.src = this.url;
    await opened;
    this.throwIfStopped(opts.signal);
    const [videoTracks, audioTracks] = await Promise.all([
      this.input!.getVideoTracks(),
      this.input!.getAudioTracks(),
    ]);
    this.throwIfStopped(opts.signal);
    this.videoTrack = videoTracks[0] ?? null;
    this.audioTrack = audioTracks[0] ?? null;

    const vCodec = this.videoTrack ? await this.videoTrack.getCodecParameterString() : null;
    this.throwIfStopped(opts.signal);
    const sbMime = buildSourceBufferMime(vCodec, this.audioTrack !== null);

    this.sourceBuffer = this.mediaSource.addSourceBuffer(sbMime);
    this.sourceBuffer.mode = "segments";
    this.sourceBuffer.addEventListener("updateend", () => {
      this.appending = false;
      this.appendFailures = 0;
      requestAnimationFrame(() => this.flushQueue());
    });

    const durationHint = this.durationHint;
    if (durationHint && isFinite(durationHint)) {
      this.mediaSource.duration = durationHint;
    } else {
      void this.input!.computeDuration().then((d) => {
        if (this.mediaSource && isFinite(d)) {
          this.mediaSource.duration = d;
        }
      });
    }
    this.throwIfStopped(opts.signal);
    videoElement.addEventListener("seeking", this.onSeeking);
    void this.startFrom(startTime);
  }

  private throwIfStopped(signal?: AbortSignal): void {
    if (this.disposed || signal?.aborted) throw new DOMException("Aborted", "AbortError");
  }

  private onSeeking = () => {
    if (!this.videoElement || this.suppressSeekHandler) return;
    const time = this.videoElement.currentTime;
    if (this.seekDebounce) clearTimeout(this.seekDebounce);
    this.seekDebounce = setTimeout(() => this.handleSeek(time), 250);
  };

  private handleSeek(time: number): void {
    if (this.isTimeBuffered(time)) return;
    this.startFrom(time)
      .then(() => {
        if (this.videoElement) {
          this.suppressSeekHandler = true;
          this.videoElement.currentTime = time;
          requestAnimationFrame(() => {
            this.suppressSeekHandler = false;
          });
        }
      })
      .catch(() => {});
  }

  private isTimeBuffered(time: number): boolean {
    if (!this.sourceBuffer) return false;
    const buffered = this.sourceBuffer.buffered;
    for (let i = 0; i < buffered.length; i++) {
      const start = buffered.start(i);
      const end = buffered.end(i);
      if (time + 0.35 >= start && time <= end - 0.15) return true;
    }
    return false;
  }

  private tryStartPlayback() {
    if (this.playbackStarted || !this.videoElement) return;
    const buffered = this.sourceBuffer?.buffered;
    if (!buffered || buffered.length === 0) return;
    this.playbackStarted = true;
    void this.videoElement.play().catch(() => {});
  }

  private flushQueue() {
    if (
      this.disposed ||
      !this.managedStreaming ||
      this.appendFailures >= 3 ||
      this.appending ||
      !this.sourceBuffer ||
      this.sourceBuffer.updating
    )
      return;
    if (this.appendQueue.length === 0) return;
    this.appending = true;
    const chunk = this.appendQueue.shift()!;
    try {
      this.sourceBuffer.appendBuffer(chunk as BufferSource);
      this.tryStartPlayback();
    } catch (err) {
      this.appending = false;
      if (err instanceof DOMException && err.name === "QuotaExceededError") {
        this.appendQueue.unshift(chunk);
        // Without room now, playback makes room: keep the chunk and try again.
        if (!this.evictOldData()) setTimeout(() => this.flushQueue(), 1000);
      } else {
        // Never discard an fMP4 init/media chunk. Losing one corrupts every
        // later append, which is especially easy during iOS MMS transitions.
        this.appendQueue.unshift(chunk);
        this.appendFailures++;
        if (this.appendFailures < 3) {
          setTimeout(() => this.flushQueue(), 250);
        } else {
          this.onFatalError?.(err);
        }
      }
    }
  }

  /** Drop played data. The `updateend` event continues the queue. */
  private evictOldData(): boolean {
    if (!this.sourceBuffer || !this.videoElement || this.sourceBuffer.updating) return false;
    const buffered = this.sourceBuffer.buffered;
    if (buffered.length === 0) return false;
    const currentTime = this.videoElement.currentTime;
    const bufferStart = buffered.start(0);
    const evictEnd = Math.max(bufferStart, currentTime - 30);
    if (evictEnd <= bufferStart) return false;
    try {
      this.sourceBuffer.remove(bufferStart, evictEnd);
      return true;
    } catch {
      return false;
    }
  }

  async startFrom(startTime: number): Promise<void> {
    if (this.disposed) return;
    const gen = ++this.generation;
    const stopped = () => this.disposed || gen !== this.generation;
    try {
      if (this.currentOutput) {
        this.currentOutput.cancel().catch(() => {});
        this.currentOutput = null;
      }
      this.appendQueue = [];
      this.appending = false;
      const videoTrack = this.videoTrack;
      if (!this.input || !videoTrack || stopped()) return;
      const videoSink = new EncodedPacketSink(videoTrack);
      let startPacket = await videoSink.getKeyPacket(startTime);
      if (stopped()) return;
      if (!startPacket) {
        // A valid MKV can start after zero. Keep its original timestamps.
        startPacket = await videoSink.getFirstKeyPacket({ verifyKeyPackets: true });
        if (stopped()) return;
      }
      if (!startPacket) {
        throw new Error("No playable video keyframe was found. Try Download File.");
      }

      const writable = new WritableStream<StreamTargetChunk>({
        write: (chunk) => {
          if (stopped()) return;
          this.appendQueue.push(new Uint8Array(chunk.data));
          this.flushQueue();
        },
      });

      const output = new Output({
        format: new Mp4OutputFormat({ fastStart: "fragmented", minimumFragmentDuration: 0.25 }),
        target: new StreamTarget(writable),
      });

      const videoSource = new EncodedVideoPacketSource(videoTrack.codec!);
      output.addVideoTrack(videoSource);

      let audioSampleSink: AudioSampleSink | null = null;
      let audioSource: AudioSampleSource | null = null;
      if (this.audioTrack) {
        audioSampleSink = new AudioSampleSink(this.audioTrack);
        audioSource = new AudioSampleSource({ codec: "aac", bitrate: QUALITY_HIGH });
        output.addAudioTrack(audioSource);
      }

      await output.start();
      if (stopped()) {
        await output.cancel().catch(() => {});
        return;
      }
      this.currentOutput = output;

      void (async () => {
        try {
          const config = await videoTrack.getDecoderConfig();
          if (stopped()) return;
          const videoDone = (async () => {
            let first = true;
            for await (const packet of videoSink.packets(startPacket)) {
              if (stopped()) break;
              try {
                await videoSource.add(
                  packet,
                  first && config ? { decoderConfig: config } : undefined,
                );
                if (stopped()) break;
                first = false;
              } catch {
                break;
              }
            }
          })();

          const audioDone = (async () => {
            if (!audioSampleSink || !audioSource) return;
            for await (const sample of audioSampleSink.samples(startTime)) {
              // Always close the sample, on every exit path, so WebCodecs never
              // GCs an unclosed AudioSample (the "garbage collected without close"
              // warning).
              try {
                if (stopped()) break;
                await audioSource.add(sample);
                if (stopped()) break;
              } catch {
                break;
              } finally {
                sample.close();
              }
            }
          })();

          await Promise.all([videoDone, audioDone]);
          if (!stopped()) {
            try {
              await output.finalize();
            } catch {}
          }
        } catch {}
      })();
    } catch (err) {
      // attach starts remux without awaiting it; never leak a rejected startup.
      if (!stopped()) this.onFatalError?.(err);
    }
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.managedStreaming = false;
    this.onFatalError = null;
    this.generation++;
    if (this.seekDebounce) clearTimeout(this.seekDebounce);
    if (this.videoElement) {
      this.videoElement.removeEventListener("seeking", this.onSeeking);
    }
    if (this.currentOutput) {
      this.currentOutput.cancel().catch(() => {});
    }
    if (this.input) {
      this.input[Symbol.dispose]();
    }
    if (this.url) {
      URL.revokeObjectURL(this.url);
    }
  }
}

/** The remux copies the video and always encodes the audio to AAC. */
export function hasWebCodecsSupport(): boolean {
  return (
    typeof globalThis.VideoDecoder !== "undefined" &&
    typeof globalThis.AudioDecoder !== "undefined" &&
    typeof globalThis.AudioEncoder !== "undefined"
  );
}
