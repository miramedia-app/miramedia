import {
  BlobSource,
  BufferTarget,
  EncodedPacket,
  EncodedPacketSink,
  EncodedVideoPacketSource,
  Input,
  MatroskaInputFormat,
  MkvOutputFormat,
  Mp4InputFormat,
  Output,
  type InputVideoTrack,
} from "mediabunny";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StreamingPlayer } from "@/lib/mediabunny";

// One real 16x16 black H.264 IDR frame, without FFmpeg's optional SEI metadata.
// Tests use real Matroska packet lookup and inspect the remuxed MP4 packets.
const FRAME = Uint8Array.from(Buffer.from("AAAACmWIhDomKAAJAuA=", "base64"));
const CONFIG = {
  codec: "avc1.42c00a",
  codedWidth: 16,
  codedHeight: 16,
  description: Uint8Array.from(
    Buffer.from("AULACv/hABVnQsAK2nsBEAAAAwAQAAADACDxImoBAARozg/I", "base64"),
  ),
};

const players: StreamingPlayer[] = [];
const inputs: Input[] = [];
afterEach(() => {
  for (const player of players.splice(0)) {
    const state = player as unknown as { currentOutput: Output | null };
    if (state.currentOutput?.state === "finalized") state.currentOutput = null;
    player.dispose();
  }
  for (const input of inputs.splice(0)) input.dispose();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (err: Error) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function fixture() {
  const target = new BufferTarget();
  const output = new Output({ format: new MkvOutputFormat(), target });
  const source = new EncodedVideoPacketSource("avc");
  output.addVideoTrack(source);
  await output.start();
  for (const timestamp of [0.021, 2.021, 4.021]) {
    await source.add(new EncodedPacket(FRAME, "key", timestamp, 1), { decoderConfig: CONFIG });
  }
  await output.finalize();
  const input = new Input({
    source: new BlobSource(new Blob([target.buffer!])),
    formats: [new MatroskaInputFormat()],
  });
  inputs.push(input);
  const track = (await input.getVideoTracks())[0];
  vi.stubGlobal("ManagedMediaSource", undefined);
  vi.stubGlobal("MediaSource", class extends EventTarget {});
  const player = new StreamingPlayer({ type: "blob", blob: new Blob([]) });
  players.push(player);
  const state = player as unknown as {
    input: Input;
    videoTrack: InputVideoTrack;
    currentOutput: Output | null;
    appendQueue: Uint8Array[];
  };
  state.input = input;
  state.videoTrack = track;
  const finished = deferred<void>();
  const finalize = Output.prototype.finalize;
  vi.spyOn(Output.prototype, "finalize").mockImplementation(async function (this: Output) {
    await finalize.call(this);
    finished.resolve();
  });
  const failures: unknown[] = [];
  player.onFatalError = (err) => {
    failures.push(err);
  };
  return { player, state, track, finished, failures };
}

async function firstOutputTimestamp(state: { appendQueue: Uint8Array[] }) {
  const input = new Input({
    source: new BlobSource(new Blob([Buffer.concat(state.appendQueue)])),
    formats: [new Mp4InputFormat()],
  });
  inputs.push(input);
  const track = (await input.getVideoTracks())[0];
  return (await new EncodedPacketSink(track).getFirstKeyPacket({ verifyKeyPackets: true }))
    ?.timestamp;
}

describe("remux startup keyframes", () => {
  it("starts a positive-timestamp stream from its first real keyframe", async () => {
    const { player, state, finished, failures } = await fixture();
    await player.startFrom(0);
    expect(state.currentOutput).not.toBeNull();
    await finished.promise;
    expect(await firstOutputTimestamp(state)).toBeCloseTo(0.021, 4);
    expect(failures).toEqual([]);
  });

  it("preserves the keyframe at or before an ordinary seek", async () => {
    const { player, state, finished, failures } = await fixture();
    await player.startFrom(3);
    expect(state.currentOutput).not.toBeNull();
    await finished.promise;
    expect(await firstOutputTimestamp(state)).toBeCloseTo(2.021, 4);
    expect(failures).toEqual([]);
  });

  it("reports an empty packet stream as fatal instead of returning silently", async () => {
    const { player, state, failures } = await fixture();
    vi.spyOn(EncodedPacketSink.prototype, "getKeyPacket").mockResolvedValue(null);
    vi.spyOn(EncodedPacketSink.prototype, "getFirstKeyPacket").mockResolvedValue(null);
    await expect(player.startFrom(0)).resolves.toBeUndefined();
    expect(state.currentOutput).toBeNull();
    expect(failures).toHaveLength(1);
    expect(failures[0]).toBeInstanceOf(Error);
  });

  it("does not start an already disposed player", async () => {
    const { player, state, failures } = await fixture();
    player.dispose();
    await expect(player.startFrom(0)).resolves.toBeUndefined();
    expect(state.currentOutput).toBeNull();
    expect(failures).toEqual([]);
  });

  it("ignores disposal errors while target keyframe lookup is pending", async () => {
    const { player, state, failures } = await fixture();
    const gate = deferred<EncodedPacket | null>();
    vi.spyOn(EncodedPacketSink.prototype, "getKeyPacket").mockReturnValueOnce(gate.promise);
    const started = player.startFrom(0);
    player.dispose();
    gate.reject(new Error("input was disposed"));
    await expect(started).resolves.toBeUndefined();
    expect(state.currentOutput).toBeNull();
    expect(failures).toEqual([]);
  });

  it("does not start after disposal during first-keyframe fallback", async () => {
    const { player, state, failures } = await fixture();
    const gate = deferred<EncodedPacket | null>();
    let entered = false;
    vi.spyOn(EncodedPacketSink.prototype, "getKeyPacket").mockResolvedValueOnce(null);
    vi.spyOn(EncodedPacketSink.prototype, "getFirstKeyPacket").mockImplementationOnce(() => {
      entered = true;
      return gate.promise;
    });
    const started = player.startFrom(0);
    await vi.waitFor(() => expect(entered).toBe(true), { interval: 1, timeout: 100 });
    player.dispose();
    gate.reject(new Error("input was disposed"));
    await expect(started).resolves.toBeUndefined();
    expect(state.currentOutput).toBeNull();
    expect(failures).toEqual([]);
  });

  it("cannot replace newer seek output when an old fallback resolves", async () => {
    const { player, state, finished, track, failures } = await fixture();
    const first = await new EncodedPacketSink(track).getFirstKeyPacket({ verifyKeyPackets: true });
    const gate = deferred<EncodedPacket | null>();
    let entered = false;
    vi.spyOn(EncodedPacketSink.prototype, "getKeyPacket").mockResolvedValueOnce(null);
    vi.spyOn(EncodedPacketSink.prototype, "getFirstKeyPacket").mockImplementationOnce(() => {
      entered = true;
      return gate.promise;
    });
    const oldStart = player.startFrom(0);
    await vi.waitFor(() => expect(entered).toBe(true), { interval: 1, timeout: 100 });
    await player.startFrom(3);
    const newerOutput = state.currentOutput;
    expect(newerOutput).not.toBeNull();
    gate.resolve(first);
    await oldStart;
    await finished.promise;
    expect(state.currentOutput).toBe(newerOutput);
    expect(await firstOutputTimestamp(state)).toBeCloseTo(2.021, 4);
    expect(failures).toEqual([]);
  });

  it("cancels an output opened after disposal", async () => {
    const { player, state, failures } = await fixture();
    const gate = deferred<void>();
    const startedOutputs: Output[] = [];
    const start = Output.prototype.start;
    vi.spyOn(Output.prototype, "start").mockImplementationOnce(async function (this: Output) {
      startedOutputs.push(this);
      await start.call(this);
      await gate.promise;
    });
    const started = player.startFrom(3);
    await vi.waitFor(() => expect(startedOutputs).toHaveLength(1), { interval: 1, timeout: 100 });
    player.dispose();
    gate.resolve();
    await started;
    expect(state.currentOutput).toBeNull();
    expect(startedOutputs[0].state).toBe("canceled");
    expect(failures).toEqual([]);
  });
});
