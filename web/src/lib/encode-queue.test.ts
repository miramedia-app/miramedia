import { describe, expect, it } from "vitest";
import type { EncodeJobList, EncodeJobRead } from "@/lib/api/gen/models";
import { encodeTabFromFilter, loadEncodePage } from "./encode-queue";

const job = (id: string, date: string) => ({ id, created_at: date }) as EncodeJobRead;

describe("encode queue paging", () => {
  it("loads page 100 in one request and keeps the server order and total", async () => {
    const page: EncodeJobList = {
      items: [job("later", "2026-09-01T00:00:00Z"), job("earlier", "2026-09-01T00:00:00Z")],
      total: 6000,
      offset: 4950,
      limit: 50,
    };
    const calls: unknown[] = [];
    const result = await loadEncodePage("history", (100 - 1) * 50, 50, async (query) => {
      calls.push(query);
      return page;
    });
    expect(calls).toEqual([{ group: "history", offset: 4950, limit: 50 }]);
    expect(result).toEqual(page);
    expect(result.items.map((item) => item.id)).toEqual(["later", "earlier"]);
  });

  it("propagates an API failure", async () => {
    const failure = new Error("Failed to load encode jobs");
    await expect(
      loadEncodePage("active", 4950, 50, async () => {
        throw failure;
      }),
    ).rejects.toBe(failure);
  });
});

describe("encode queue tab from the list URL", () => {
  it.each([
    [null, "all"],
    ["group:active", "active"],
    ["group:history", "history"],
    ["group:active,history", "all"],
    ["!group:active", "history"],
    ["group:bogus", "all"],
    ["kind:movie&group:history", "history"],
  ] as const)("maps %s to %s", (filter, tab) => {
    expect(encodeTabFromFilter(filter)).toBe(tab);
  });

  it("omits the group for All so the server returns every job", async () => {
    const calls: unknown[] = [];
    await loadEncodePage("all", 0, 50, async (query) => {
      calls.push(query);
      return { items: [], total: 0, offset: 0, limit: 50 };
    });
    expect(calls).toEqual([{ offset: 0, limit: 50 }]);
  });
});
