import { describe, expect, it } from "vitest";

import { bulkMutate, isAlreadyGone } from "@/lib/bulk-mutate";

describe("bulkMutate", () => {
  it("reports every item as ok when no op throws", async () => {
    const res = await bulkMutate([1, 2, 3], async () => ({ ok: true }));
    expect(res).toEqual({ ok: 3, failed: 0, okItems: [1, 2, 3], failedItems: [] });
  });

  it("reports every item as failed when every op throws", async () => {
    const res = await bulkMutate(["a", "b"], async () => {
      throw new Error("nope");
    });
    expect(res.ok).toBe(0);
    expect(res.failed).toBe(2);
    expect(res.failedItems).toEqual(["a", "b"]);
  });

  it("splits mixed results and preserves input order", async () => {
    const res = await bulkMutate([1, 2, 3, 4], async (n) => {
      if (n % 2 === 0) throw new Error("bad");
    });
    expect(res.okItems).toEqual([1, 3]);
    expect(res.failedItems).toEqual([2, 4]);
    expect(res.ok).toBe(2);
    expect(res.failed).toBe(2);
  });

  it("counts a thrown op as one failed item and keeps the others", async () => {
    const res = await bulkMutate([1, 2, 3], async (n) => {
      if (n === 2) throw new Error("409");
    });
    expect(res.okItems).toEqual([1, 3]);
    expect(res.failedItems).toEqual([2]);
  });

  it("never exceeds the concurrency limit", async () => {
    let inFlight = 0;
    let peak = 0;
    const items = Array.from({ length: 20 }, (_, i) => i);
    await bulkMutate(
      items,
      async () => {
        inFlight += 1;
        peak = Math.max(peak, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 1));
        inFlight -= 1;
        return true;
      },
      3,
    );
    expect(peak).toBeLessThanOrEqual(3);
    expect(peak).toBeGreaterThan(1);
  });

  it("returns empty counts for an empty item list", async () => {
    const res = await bulkMutate([], async () => true);
    expect(res).toEqual({ ok: 0, failed: 0, okItems: [], failedItems: [] });
  });
});

describe("isAlreadyGone", () => {
  it("treats 2xx and 404 as success so a repeat DELETE is not a failure", () => {
    expect(isAlreadyGone({ ok: true, status: 204 })).toBe(true);
    expect(isAlreadyGone({ ok: false, status: 404 })).toBe(true);
    expect(isAlreadyGone({ ok: false, status: 500 })).toBe(false);
    expect(isAlreadyGone({ ok: false, status: 403 })).toBe(false);
  });
});
