import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { waitForEvent } from "@/lib/wait-for-event";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("waitForEvent", () => {
  it("resolves on the event", async () => {
    const target = new EventTarget();
    const done = waitForEvent(target, "sourceopen");
    target.dispatchEvent(new Event("sourceopen"));
    await done;
  });
  it("rejects on later abort", async () => {
    const controller = new AbortController();
    const done = waitForEvent(new EventTarget(), "sourceopen", { signal: controller.signal });
    const result = expect(done).rejects.toMatchObject({ name: "AbortError" });
    controller.abort();
    await result;
  });
  it("rejects an already aborted signal", async () => {
    await expect(
      waitForEvent(new EventTarget(), "sourceopen", { signal: AbortSignal.abort() }),
    ).rejects.toMatchObject({ name: "AbortError" });
  });
  it("times out only at the deadline", async () => {
    let settled = false;
    const done = waitForEvent(new EventTarget(), "sourceopen", {
      timeoutMs: 50,
      timeoutMessage: "pipeline timeout",
    });
    const result = done.catch((error: Error) => {
      settled = true;
      return error.message;
    });
    await vi.advanceTimersByTimeAsync(49);
    expect(settled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(await result).toBe("pipeline timeout");
  });
  it("clears the timer after success", async () => {
    const target = new EventTarget();
    const done = waitForEvent(target, "sourceopen", { timeoutMs: 50 });
    target.dispatchEvent(new Event("sourceopen"));
    await done;
    await vi.advanceTimersByTimeAsync(100);
    expect(vi.getTimerCount()).toBe(0);
  });
  it("ignores a later event after abort", async () => {
    const target = new EventTarget();
    const controller = new AbortController();
    let resolved = false;
    const done = waitForEvent(target, "sourceopen", {
      signal: controller.signal,
      timeoutMs: 50,
    }).then(
      () => {
        resolved = true;
      },
      (error: Error) => error.name,
    );
    controller.abort();
    target.dispatchEvent(new Event("sourceopen"));
    expect(await done).toBe("AbortError");
    expect(resolved).toBe(false);
    expect(vi.getTimerCount()).toBe(0);
  });
});
