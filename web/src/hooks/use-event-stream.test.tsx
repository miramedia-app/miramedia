// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { useEventStream } from "@/hooks/use-event-stream";
import { stubApiFetch } from "@/test-utils/api-fetch";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  readyState = 0;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close() {
    this.closed = true;
  }
  emit(type: string, data: string) {
    for (const fn of this.listeners.get(type) ?? []) fn({ data } as MessageEvent);
  }
}

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("useEventStream", () => {
  it("delivers parsed payloads and raw non-JSON data for initial keys", () => {
    const received: unknown[] = [];
    renderHook(() =>
      useEventStream({
        handlers: {
          a: (data, type) => received.push([data, type]),
          b: (data, type) => received.push([data, type]),
        },
      }),
    );
    FakeEventSource.instances[0].emit("a", '{"x":1}');
    FakeEventSource.instances[0].emit("b", "raw data");
    expect(received).toEqual([
      [{ x: 1 }, "a"],
      ["raw data", "b"],
    ]);
  });
  it("uses the latest function without reconnecting", () => {
    const received: string[] = [];
    const { rerender } = renderHook(({ handler }) => useEventStream({ handlers: { a: handler } }), {
      initialProps: {
        handler: () => {
          received.push("old");
        },
      },
    });
    FakeEventSource.instances[0].emit("a", "1");
    rerender({
      handler: () => {
        received.push("new");
      },
    });
    FakeEventSource.instances[0].emit("a", "2");
    expect(received).toEqual(["old", "new"]);
    expect(FakeEventSource.instances).toHaveLength(1);
  });
  it("does not connect while disabled and closes on unmount", () => {
    const { rerender, unmount } = renderHook(
      ({ enabled }) => useEventStream({ enabled, handlers: { a: () => {} } }),
      {
        initialProps: { enabled: false },
      },
    );
    expect(FakeEventSource.instances).toHaveLength(0);
    rerender({ enabled: true });
    expect(FakeEventSource.instances).toHaveLength(1);
    unmount();
    expect(FakeEventSource.instances[0].closed).toBe(true);
  });
  it("waits longer after each failed attempt, up to 16s, and starts again at 1s after a connection", () => {
    vi.useFakeTimers();
    renderHook(() => useEventStream({ handlers: { a: () => {} } }));
    const sources = FakeEventSource.instances;
    const expectNextAttemptAfter = (delay: number) => {
      const attempts = sources.length;
      sources.at(-1)!.onerror?.();
      vi.advanceTimersByTime(delay - 1);
      expect(sources).toHaveLength(attempts);
      vi.advanceTimersByTime(1);
      expect(sources).toHaveLength(attempts + 1);
    };
    for (const delay of [1000, 2000, 4000, 8000, 16000, 16000]) expectNextAttemptAfter(delay);

    sources.at(-1)!.onopen?.();
    expectNextAttemptAfter(1000);
    expectNextAttemptAfter(2000);
  });
  it("does not connect again when it unmounts during the retry delay", () => {
    vi.useFakeTimers();
    const { unmount } = renderHook(() => useEventStream({ handlers: { a: () => {} } }));
    FakeEventSource.instances[0].onerror?.();
    unmount();
    vi.advanceTimersByTime(60_000);
    expect(FakeEventSource.instances).toHaveLength(1);
  });
  it("delivers events with a name that was added later", () => {
    const received: unknown[] = [];
    const { rerender } = renderHook(({ handlers }) => useEventStream({ handlers }), {
      initialProps: { handlers: {} as Record<string, (data: unknown) => void> },
    });
    rerender({ handlers: { b: (data) => received.push(data) } });
    FakeEventSource.instances[0].emit("b", "1");
    expect(received).toEqual([1]);
    expect(FakeEventSource.instances).toHaveLength(1);
  });
  it("uses one connection for all subscribers and closes it with the last one", () => {
    const received: string[] = [];
    const first = renderHook(() =>
      useEventStream({ handlers: { a: () => received.push("first") } }),
    );
    const second = renderHook(() =>
      useEventStream({ handlers: { a: () => received.push("second"), b: () => {} } }),
    );
    expect(FakeEventSource.instances).toHaveLength(1);
    FakeEventSource.instances[0].emit("a", "1");
    expect(received).toEqual(["first", "second"]);

    first.unmount();
    expect(FakeEventSource.instances[0].closed).toBe(false);
    FakeEventSource.instances[0].emit("a", "1");
    expect(received).toEqual(["first", "second", "second"]);
    second.unmount();
    expect(FakeEventSource.instances[0].closed).toBe(true);
  });
  it.each([
    [2, 1],
    [0, 0],
  ])("readyState %i after an error gives %i login checks", (readyState, checks) => {
    vi.useFakeTimers();
    const api = stubApiFetch({ "GET /api/v1/users/me": () => ({ status: 401, body: {} }) });
    renderHook(() => useEventStream({ handlers: { a: () => {} } }));
    const source = FakeEventSource.instances[0];
    source.readyState = readyState;
    source.onerror?.();
    expect(api.callsTo("GET /api/v1/users/me")).toHaveLength(checks);
  });
});
