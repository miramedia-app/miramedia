// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { useEventStream } from "@/hooks/use-event-stream";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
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
  it("warns once per key change without binding added names", () => {
    vi.stubEnv("NODE_ENV", "development");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const received: unknown[] = [];
    const initial: Record<string, (data: unknown, type: string) => void> = { a: () => {} };
    const { rerender } = renderHook(({ handlers }) => useEventStream({ handlers }), {
      initialProps: { handlers: initial },
    });
    const changed = {
      ...initial,
      b: (data: unknown) => {
        received.push(data);
      },
    };
    rerender({ handlers: changed });
    rerender({ handlers: { ...changed } });
    expect(warn).toHaveBeenCalledExactlyOnceWith(expect.stringContaining("useEventStream"));
    expect(FakeEventSource.instances).toHaveLength(1);
    FakeEventSource.instances[0].emit("b", "1");
    expect(received).toEqual([]);
  });
  it("does not warn in production", () => {
    vi.stubEnv("NODE_ENV", "production");
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const initial: Record<string, (data: unknown, type: string) => void> = { a: () => {} };
    const { rerender } = renderHook(({ handlers }) => useEventStream({ handlers }), {
      initialProps: { handlers: initial },
    });
    rerender({ handlers: { ...initial, b: () => {} } });
    expect(warn).not.toHaveBeenCalled();
    expect(FakeEventSource.instances).toHaveLength(1);
  });
});
