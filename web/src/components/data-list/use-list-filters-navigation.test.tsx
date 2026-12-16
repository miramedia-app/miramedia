// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, renderHook, screen } from "@testing-library/react";

import { back, deliver, nav, navigateExternal, resetNav } from "@/test-utils/next-router";

vi.mock("next/navigation", async () => (await import("@/test-utils/next-router")).navigationMock);
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

import { DataList } from "./data-list";
import type { ColumnDef } from "./types";
import { useListFilters } from "./use-list-filters";

function params() {
  return new URLSearchParams(nav.search);
}

function renderList(entries: string[], opts?: Parameters<typeof useListFilters>[0]) {
  resetNav(entries);
  return renderHook(() => useListFilters(opts));
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

async function settle(run: () => void) {
  await act(async () => {
    run();
  });
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useListFilters URL state", () => {
  it("adopts every list field from an external URL change and keeps its page", async () => {
    const { result } = renderList(["q=old"]);

    await settle(() =>
      navigateExternal("f=state%3Acorrupt&q=alpha&s=name&g=kind&p=3&ps=20&tab=storage"),
    );
    expect(result.current.filters).toEqual([
      { facetId: "state", operator: "includes", values: ["corrupt"] },
    ]);
    expect(result.current.search).toBe("alpha");
    expect(result.current.sort).toBe("name");
    expect(result.current.group).toBe("kind");
    expect(result.current.page).toBe(3);
    expect(result.current.pageSize).toBe(20);

    await advance(1000);
    expect(nav.replaces).toEqual([]);
    expect(params().get("p")).toBe("3");
  });

  it("commits typed search once after the debounce, at page 1", async () => {
    const { result } = renderList(["p=3&tab=storage"]);
    act(() => result.current.setSearch("alpha"));
    expect(result.current.search).toBe("alpha");
    expect(result.current.page).toBe(1);

    await advance(199);
    expect(nav.replaces).toEqual([]);
    await advance(1);
    expect(nav.replaces).toEqual(["/list?tab=storage&q=alpha"]);

    await advance(1000);
    expect(nav.replaces).toHaveLength(1);
    expect(result.current.search).toBe("alpha");
    expect(result.current.page).toBe(1);
  });

  it("shows its own navigation at once while it is in flight", async () => {
    const { result } = renderList(["q=alpha"]);
    nav.hold = true;
    await settle(() => result.current.setPage(3));
    expect(result.current.page).toBe(3);
    expect(params().has("p")).toBe(false);

    await settle(() => deliver(0));
    expect(params().get("p")).toBe("3");
    expect(result.current.page).toBe(3);
  });

  it("does not adopt write N's echo that arrives after write N+1 was issued", async () => {
    const { result } = renderList([""]);
    nav.hold = true;
    act(() => result.current.setSearch("a"));
    await advance(200);
    act(() => result.current.setSearch("ab"));
    await advance(200);
    expect(nav.replaces).toEqual(["/list?q=a", "/list?q=ab"]);

    await settle(() => deliver(0));
    expect(result.current.search).toBe("ab");
    await settle(() => deliver(1));
    expect(result.current.search).toBe("ab");
    expect(params().get("q")).toBe("ab");

    await advance(1000);
    expect(nav.replaces).toHaveLength(2);
  });

  it("adopts Back to a dropped write's search, with no write", async () => {
    const { result } = renderList(["q=a", ""]);
    nav.hold = true;
    act(() => result.current.setSearch("a"));
    await advance(200);
    act(() => result.current.setSearch("ab"));
    await advance(200);
    await settle(() => deliver(1));
    expect(result.current.search).toBe("ab");

    await settle(() => back());
    expect(result.current.search).toBe("a");
    await advance(1000);
    expect(nav.replaces).toEqual(["/list?q=a", "/list?q=ab"]);
    expect(nav.entries).toEqual(["q=a", "q=ab"]);
  });

  it("adopts Back after a superseded write and drops the typed draft", async () => {
    const { result } = renderList(["q=b", "q=a"]);
    nav.hold = true;
    act(() => result.current.setSearch("b"));
    await advance(200);
    act(() => result.current.setSearch("a"));
    await advance(200);
    await settle(() => deliver(1));
    expect(result.current.search).toBe("a");

    act(() => result.current.setSearch("c"));
    await settle(() => back());
    expect(result.current.search).toBe("b");
    await advance(1000);
    expect(nav.replaces).toEqual(["/list?q=b", "/list?q=a"]);
    expect(nav.entries).toEqual(["q=b", "q=a"]);
  });

  it("drops the draft on Back even when Back lands on the in-flight search", async () => {
    const { result } = renderList(["q=b", "q=a"]);
    nav.hold = true;
    act(() => result.current.setSearch("b"));
    await advance(200);
    act(() => result.current.setSearch("c"));
    await settle(() => back());
    expect(result.current.search).toBe("b");
    await advance(1000);
    expect(nav.replaces).toEqual(["/list?q=b"]);
    expect(nav.entries).toEqual(["q=b", "q=a"]);
  });

  it("keeps the page when a search changes only by whitespace at the ends", async () => {
    const { result } = renderList(["q=a-&p=2"]);
    act(() => result.current.setSearch("a- "));
    await advance(200);
    expect(result.current.page).toBe(2);
    expect(params().get("p")).toBe("2");
  });

  it("keeps the same filters array while only the search changes", async () => {
    const { result } = renderList([`f=${encodeURIComponent("state:open")}`]);
    const before = result.current.filters;
    act(() => result.current.setSearch("row"));
    expect(result.current.filters).toBe(before);
    await advance(200);
    expect(result.current.filters).toBe(before);
  });

  it("keeps text typed while its own navigation is in flight", async () => {
    const { result } = renderList([""]);
    nav.hold = true;
    act(() => result.current.setSearch("ab"));
    await advance(200);
    act(() => result.current.setSearch("abc"));
    await settle(() => deliver(0));
    expect(params().get("q")).toBe("ab");
    expect(result.current.search).toBe("abc");

    nav.hold = false;
    await advance(200);
    expect(nav.replaces).toEqual(["/list?q=ab", "/list?q=abc"]);
    expect(result.current.search).toBe("abc");
  });

  it("keeps a pending draft across an unrelated param change, and keeps that param", async () => {
    const { result } = renderList(["q=alpha"]);
    act(() => result.current.setSearch("beta"));
    await advance(100);
    await settle(() => navigateExternal("q=alpha&mt=show&fid=f-1"));
    expect(result.current.search).toBe("beta");

    await advance(200);
    expect(Object.fromEntries(params())).toEqual({ q: "beta", mt: "show", fid: "f-1" });
    expect(result.current.search).toBe("beta");
  });

  it("back to another search cancels the pending draft", async () => {
    const { result } = renderList(["q=alpha", "q=beta&p=2"]);
    act(() => result.current.setSearch("gamma"));
    await advance(100);
    await settle(() => back());
    expect(result.current.search).toBe("alpha");
    expect(result.current.page).toBe(1);

    await advance(1000);
    expect(nav.replaces).toEqual([]);
    expect(nav.entries).toEqual(["q=alpha", "q=beta&p=2"]);
  });

  it("a search change after a page-size adoption still resets the page", async () => {
    const { result } = renderList(["q=alpha"]);
    await settle(() => navigateExternal("q=alpha&ps=100"));
    expect(result.current.pageSize).toBe(100);
    await settle(() => result.current.setPage(3));
    expect(params().get("p")).toBe("3");

    act(() => result.current.setSearch("beta"));
    expect(result.current.page).toBe(1);
    await advance(200);
    expect(params().get("q")).toBe("beta");
    expect(params().has("p")).toBe(false);
    expect(params().get("ps")).toBe("100");
  });

  it.each([
    ["sort", "newest", { defaultSort: "newest" }, "s"],
    ["group", "bucket", { defaultGroup: "bucket" }, "g"],
  ] as const)(
    "keeps an explicit empty %s over its default",
    async (field, fallback, opts, param) => {
      const { result } = renderList([""], opts);
      await settle(() => {
        if (field === "sort") result.current.setSort("");
        else result.current.setGroup("");
      });
      expect(params().get(param)).toBe("");
      expect(result.current[field]).toBe("");

      await settle(() => navigateExternal(""));
      expect(result.current[field]).toBe(fallback);
      await settle(() => navigateExternal(`${param}=`));
      expect(result.current[field]).toBe("");
    },
  );
});

describe("DataList page clamp", () => {
  type Row = { id: string; name: string };
  const COLUMNS: ColumnDef<Row>[] = [
    { id: "name", header: "Name", width: "1fr", render: (r) => r.name },
  ];
  const ROWS: Row[] = Array.from({ length: 500 }, (_, i) => ({
    id: `r${i}`,
    name: i === 0 ? "needle" : `row ${i}`,
  }));

  function renderLocalList(search: string) {
    resetNav([search]);
    render(
      <DataList<Row>
        data={ROWS}
        getId={(r) => r.id}
        columns={COLUMNS}
        searchMatch={(r, q) => r.name.includes(q)}
      />,
    );
  }

  // Next commits navigations in a Transition, where useDeferredValue does not
  // lag; an urgent URL update leaves the filter one render behind.
  it("keeps an urgently navigated page while the filter still runs on the previous search", async () => {
    renderLocalList("q=needle");
    await advance(0);

    await settle(() => navigateExternal("p=5", { urgent: true }));
    await advance(1000);
    expect(nav.replaces).toEqual([]);
    expect(params().get("p")).toBe("5");
    expect(screen.getByText(/^Showing/).textContent).toBe("Showing 201–250 of 500");
  });

  it("snaps a page past the end once the total belongs to the current search", async () => {
    renderLocalList("");
    await advance(0);

    await settle(() => navigateExternal("q=needle&p=5"));
    await advance(1000);
    expect(params().get("q")).toBe("needle");
    expect(params().has("p")).toBe(false);
  });
});
