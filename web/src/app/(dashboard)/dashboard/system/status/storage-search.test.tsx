// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import { ConfirmHost } from "@/components/confirm-dialog";
import { STORAGE_HEALTH_ERROR_MESSAGE, STORAGE_SEARCH_INVALID_MESSAGE } from "@/lib/status";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { back, deliver, forward, nav, resetNav, router } from "@/test-utils/next-router";

vi.mock("next/navigation", async () => (await import("@/test-utils/next-router")).navigationMock);

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: { href: string; children: ReactNode }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

import { qk } from "@/lib/query-keys";

import { StatusStoragePanel } from "./storage-panel";

const SUMMARY = "GET /api/v1/diagnostics/storage";
const FILES = "GET /api/v1/diagnostics/storage/files";
const DETAIL = "GET /api/v1/diagnostics/storage/files/movie/f-0";
const REPAIR = "POST /api/v1/diagnostics/storage/files/movie/f-0/repair";
const SECRET = "/srv/private/secret-path.mkv";

type FilesQuery = {
  offset: number;
  limit: number;
  state?: string;
  media_type?: string;
  q?: string;
};
type ApiResult = { data?: unknown; error?: unknown };
type FilesHandler = (query: FilesQuery) => ApiResult | Promise<ApiResult>;

const summary = {
  generated_at: "2026-01-15T12:00:00Z",
  integrity_check_enabled: false,
  integrity_check_interval_hours: 24,
  freshness_note: "Library file condition.",
  missing_checked_at: null,
  counts: {
    imported: 0,
    healthy: 0,
    unknown: 0,
    corrupt: 0,
    orphaned: 0,
    pending: 0,
    missing: 0,
  },
  libraries: [],
  unconfigured_library_names: [],
  volumes: [],
};

function file(id: string, title: string) {
  return {
    media_type: "movie",
    file_id: id,
    media_id: id,
    media_title: title,
    episode: null,
    state: "corrupt",
    quality: null,
  };
}

/** Title that echoes the request, e.g. "Row 50 for alpha". */
function rowTitle(query: FilesQuery) {
  return `Row ${query.offset}${query.q ? ` for ${query.q}` : ""}`;
}

function filesPage(query: FilesQuery, items = [file(`f-${query.offset}`, rowTitle(query))]) {
  return {
    data: { items, total: 500, offset: query.offset, limit: query.limit, next_offset: null },
  };
}

function deferred() {
  let resolve!: (value: ApiResult) => void;
  const promise = new Promise<ApiResult>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

let filesHandler: FilesHandler;
let summaryHandler: () => ApiResult;
let qc: QueryClient;
let api: ReturnType<typeof stubApiFetch>;

beforeEach(() => {
  vi.useFakeTimers();
  filesHandler = (query) => filesPage(query);
  summaryHandler = () => ({ data: summary });
  const reply = (result: ApiResult) =>
    result.error === undefined
      ? { status: 200, body: result.data }
      : { status: 500, body: result.error };
  api = stubApiFetch({
    [SUMMARY]: async () => reply(await summaryHandler()),
    [FILES]: async (call) => {
      const q = call.query;
      const query: FilesQuery = { offset: Number(q.get("offset")), limit: Number(q.get("limit")) };
      if (q.has("state")) query.state = q.get("state")!;
      if (q.has("media_type")) query.media_type = q.get("media_type")!;
      if (q.has("q")) query.q = q.get("q")!;
      return reply(await filesHandler(query));
    },
    [REPAIR]: () => ({ status: 204 }),
    [DETAIL]: () => reply({ data: file("f-0", "Detail Movie") }),
  });
  vi.spyOn(console, "error").mockImplementation(() => {});
  // The Clear button refocuses the input, which opens the suggestions popover.
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  Element.prototype.scrollIntoView = () => undefined;
});

afterEach(() => {
  cleanup();
  qc?.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

function filesQueries(): FilesQuery[] {
  return api.callsTo(FILES).map((call) => {
    const q = call.query;
    const query: FilesQuery = { offset: Number(q.get("offset")), limit: Number(q.get("limit")) };
    if (q.has("state")) query.state = q.get("state")!;
    if (q.has("media_type")) query.media_type = q.get("media_type")!;
    if (q.has("q")) query.q = q.get("q")!;
    return query;
  });
}

function filesSignals(): AbortSignal[] {
  return api.callsTo(FILES).map((call) => call.signal as AbortSignal);
}

/**
 * Advance fake time, then settle in a second act: a navigation committed by a
 * fired timer only re-renders when the first act exits.
 */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1);
  });
}

async function renderPanel(...entries: string[]) {
  resetNav(entries.length > 0 ? entries : [""], "/dashboard/system/status");
  qc = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  render(
    <QueryClientProvider client={qc}>
      <StatusStoragePanel />
      <ConfirmHost />
    </QueryClientProvider>,
  );
  await advance(0);
}

function params() {
  return new URLSearchParams(nav.search);
}

function searchInput() {
  // `hidden`: the open detail sheet hides the list from the accessibility tree.
  return screen.getByRole("combobox", { hidden: true }) as HTMLInputElement;
}

function type(text: string) {
  fireEvent.change(searchInput(), { target: { value: text } });
}

function click(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

describe("storage repair", () => {
  it("sends one repair only after the confirmation", async () => {
    await renderPanel("tab=storage&mt=movie&fid=f-0");
    expect(screen.queryByRole("button", { name: "Remove the Record" })).toBeNull();

    click("Accept the Current File");
    await advance(0);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await advance(0);
    expect(api.callsTo(REPAIR)).toHaveLength(0);

    click("Accept the Current File");
    await advance(0);
    fireEvent.click(screen.getAllByRole("button", { name: "Accept the Current File" }).at(-1)!);
    await advance(0);
    expect(api.callsTo(REPAIR).map((call) => call.body)).toEqual([{ action: "accept_checksum" }]);
  });
});

describe("storage search requests", () => {
  it("rapid typing from page 3 issues one request, at offset 0 with the new text", async () => {
    await renderPanel("tab=storage&p=3");
    expect(filesQueries()).toEqual([{ offset: 100, limit: 50 }]);

    for (const text of ["a", "al", "alp", "alph", "alpha"]) {
      type(text);
      await advance(50);
    }
    expect(filesQueries()).toHaveLength(1);
    await advance(150);

    expect(filesQueries()).toEqual([
      { offset: 100, limit: 50 },
      { offset: 0, limit: 50, q: "alpha" },
    ]);
    expect(Object.fromEntries(params())).toEqual({ tab: "storage", q: "alpha" });
    expect(screen.getByText("Row 0 for alpha")).toBeTruthy();
  });

  it("a deep link requests its page, page size, facet and text", async () => {
    await renderPanel(`q=alpha&p=2&ps=20&f=${encodeURIComponent("state:corrupt")}`);

    expect(filesQueries()).toEqual([{ offset: 20, limit: 20, state: "corrupt", q: "alpha" }]);
    expect(searchInput().value).toBe("alpha");
  });

  it("the last state segment wins", async () => {
    await renderPanel(`f=${encodeURIComponent("state:corrupt&state:pending")}`);

    expect(filesQueries()).toEqual([{ offset: 0, limit: 50, state: "pending" }]);
  });

  it("back/forward restores the input and page and requests that entry", async () => {
    await renderPanel("q=alpha", "q=beta&p=2");
    expect(searchInput().value).toBe("beta");
    expect(screen.getByText("Row 50 for beta")).toBeTruthy();

    act(() => back());
    await advance(0);
    expect(searchInput().value).toBe("alpha");
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50, q: "alpha" });
    expect(screen.getByText("Row 0 for alpha")).toBeTruthy();

    act(() => forward());
    await advance(0);
    expect(searchInput().value).toBe("beta");
    expect(screen.getByText("Row 50 for beta")).toBeTruthy();

    await advance(1000);
    expect(nav.replaces).toEqual([]);
  });

  it("navigating to a cached, narrower search keeps the URL's page", async () => {
    filesHandler = (query) => {
      const page = filesPage(query);
      return query.q === "new" ? { data: { ...page.data, total: 120 } } : page;
    };
    await renderPanel("q=new&p=2");
    act(() => router.push("/dashboard/system/status?q=old&p=5"));
    await advance(0);
    expect(screen.getByText("Row 200 for old")).toBeTruthy();
    const replacesBefore = nav.replaces.length;

    act(() => back());
    await advance(1000);
    expect(Object.fromEntries(params())).toEqual({ q: "new", p: "2" });
    expect(nav.replaces).toHaveLength(replacesBefore);
    expect(screen.getByText("Row 50 for new")).toBeTruthy();
    expect(screen.getByText(/^Showing/).textContent).toBe("Showing 51–100 of 120");
    // A stale cached key may refetch, but only at the URL's offset.
    expect(
      filesQueries()
        .filter((query) => query.q === "new")
        .every((query) => query.offset === 50),
    ).toBe(true);
  });

  it("opening a row keeps the pending draft, and the draft write keeps the open detail", async () => {
    await renderPanel("tab=storage");
    type("beta");
    await advance(100);
    fireEvent.click(screen.getByText("Row 0"));
    await advance(0);
    expect(params().get("fid")).toBe("f-0");
    expect(filesQueries()).toHaveLength(1);

    await advance(200);
    expect(Object.fromEntries(params())).toEqual({
      tab: "storage",
      mt: "movie",
      fid: "f-0",
      q: "beta",
    });
    expect(searchInput().value).toBe("beta");
    expect(api.callsTo(DETAIL).length > 0).toBe(true);
  });

  it("opening a row while a search write is in flight carries that search", async () => {
    await renderPanel("q=a");
    nav.hold = true;
    type("b");
    await advance(200);
    expect(nav.replaces).toEqual(["/dashboard/system/status?q=b"]);

    nav.hold = false;
    fireEvent.click(screen.getByText("Row 0 for a"));
    await advance(0);
    // The detail navigation supersedes the held search write and carries it.
    await act(async () => deliver(0));
    expect(Object.fromEntries(params())).toEqual({ q: "b", mt: "movie", fid: "f-0" });
    expect(searchInput().value).toBe("b");
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50, q: "b" });

    await advance(1000);
    expect(nav.replaces).toHaveLength(2);
    expect(Object.fromEntries(params())).toEqual({ q: "b", mt: "movie", fid: "f-0" });
  });

  it("opening detail issues no list request", async () => {
    await renderPanel("");
    fireEvent.click(screen.getByText("Row 0"));
    await advance(1000);

    expect(params().get("mt")).toBe("movie");
    expect(filesQueries()).toHaveLength(1);
  });

  it("choosing a suggested state sends one request without the typed text", async () => {
    await renderPanel("");
    const before = filesQueries().length;

    fireEvent.focus(searchInput());
    type("Corrupt");
    await advance(0);
    fireEvent.click(screen.getByRole("option", { name: "StateCorrupt" }));
    await advance(200);

    expect(filesQueries().slice(before)).toEqual([{ offset: 0, limit: 50, state: "corrupt" }]);
    expect(params().get("q")).toBeNull();
  });

  it("navigating to an oversized ps keeps the page with a warm cache", async () => {
    await renderPanel("ps=100&p=3");
    expect(filesQueries().at(-1)).toEqual({ offset: 200, limit: 100 });

    act(() => router.push("/dashboard/system/status?ps=500&p=3"));
    await advance(0);

    expect(filesQueries().every((q) => q.offset === 200)).toBe(true);
    expect(params().get("p")).toBe("3");
    expect(params().get("ps")).toBe("100");
  });

  it("after ps=500 is canonicalized, paging then typing requests offset 0", async () => {
    await renderPanel("ps=500");
    expect(params().get("ps")).toBe("100");

    click("Next page");
    await advance(200);
    click("Next page");
    await advance(200);
    expect(filesQueries().at(-1)).toEqual({ offset: 200, limit: 100 });

    type("zeta");
    await advance(200);
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 100, q: "zeta" });
    expect(filesQueries().every((query) => query.limit === 100)).toBe(true);
  });

  it("a facet change resets the offset in the same write", async () => {
    await renderPanel(`f=${encodeURIComponent("state:corrupt")}&p=3`);

    click("Remove State filter");
    await advance(200);

    expect(filesQueries()).toEqual([
      { offset: 100, limit: 50, state: "corrupt" },
      { offset: 0, limit: 50 },
    ]);
  });

  it("clearing the text restores the unfiltered page", async () => {
    await renderPanel("q=alpha&p=2");

    type("");
    await advance(200);

    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50 });
    expect(screen.getByText("Row 0")).toBeTruthy();
  });

  it("the Clear button removes the text and the facets in one navigation", async () => {
    await renderPanel("q=alpha&f=state%3Acorrupt&p=3");

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await advance(200);

    expect(params().get("q")).toBeNull();
    expect(params().get("f")).toBeNull();
    expect(searchInput().value).toBe("");
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50 });
  });

  it.each([
    ["more than 200 code points", "😀".repeat(201)],
    ["a NUL character", "al\u0000pha"],
  ])("text with %s issues no request and shows the guard", async (_, q) => {
    await renderPanel(new URLSearchParams({ q }).toString());

    expect(filesQueries()).toEqual([]);
    expect(screen.getByText(STORAGE_SEARCH_INVALID_MESSAGE)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(screen.queryByText("No matches")).toBeNull();
  });
});

describe("storage search display", () => {
  it("a late response for a replaced search never renders", async () => {
    const alpha = deferred();
    filesHandler = (query) => (query.q === "alpha" ? alpha.promise : filesPage(query));
    await renderPanel("q=alpha");

    type("beta");
    await advance(200);
    expect(screen.getByText("Row 0 for beta")).toBeTruthy();
    expect(filesSignals()[0].aborted).toBe(true);

    await act(async () => alpha.resolve(filesPage({ offset: 0, limit: 50, q: "alpha" })));
    await advance(0);
    expect(screen.queryByText("Row 0 for alpha")).toBeNull();
    expect(screen.getByText("Row 0 for beta")).toBeTruthy();
  });

  it("keeps the previous page while the next loads, but not across a new search", async () => {
    await renderPanel("q=alpha");
    const page2 = deferred();
    const beta = deferred();
    filesHandler = (query) =>
      query.q === "beta" ? beta.promise : query.offset === 50 ? page2.promise : filesPage(query);

    click("Next page");
    await advance(200);
    expect(filesQueries().at(-1)).toEqual({ offset: 50, limit: 50, q: "alpha" });
    expect(screen.getByText("Row 0 for alpha")).toBeTruthy();
    await act(async () => page2.resolve(filesPage({ offset: 50, limit: 50, q: "alpha" })));
    await advance(0);
    expect(screen.getByText("Row 50 for alpha")).toBeTruthy();

    type("beta");
    await advance(200);
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50, q: "beta" });
    expect(screen.queryByText("Row 50 for alpha")).toBeNull();
    expect(screen.queryByText("No matches")).toBeNull();
  });

  it("renders server rows as returned, without a client re-filter", async () => {
    filesHandler = (query) => filesPage(query, [file("z-1", "Zeta Files")]);
    await renderPanel("q=s01e02");

    expect(screen.getByText("Zeta Files")).toBeTruthy();
  });

  it("an emptied page keeps the server total and Next", async () => {
    filesHandler = (query) => ({
      data: { items: [], total: 120, offset: query.offset, limit: query.limit, next_offset: 2 },
    });
    await renderPanel("q=alpha");

    expect(screen.getByText("No matches")).toBeTruthy();
    expect(screen.getByText("120")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Next page" }) as HTMLButtonElement).disabled).toBe(
      false,
    );
  });

  it("a successful search with zero matches shows the normal empty state", async () => {
    filesHandler = (query) => ({
      data: { items: [], total: 0, offset: query.offset, limit: query.limit, next_offset: null },
    });
    await renderPanel("q=absent");

    expect(screen.getByText("No matches")).toBeTruthy();
    expect(screen.queryByText("Failed to load files")).toBeNull();
  });
});

describe("storage search failures", () => {
  it.each([
    ["HTTP error", (): Promise<ApiResult> => Promise.resolve({ error: { detail: SECRET } })],
    ["rejected request", (): Promise<ApiResult> => Promise.reject(new Error(SECRET))],
  ])("a search %s shows an error, not empty results, and Retry recovers", async (_, failure) => {
    filesHandler = (query) => (query.q ? failure() : filesPage(query));
    await renderPanel(`tab=storage&f=${encodeURIComponent("state:corrupt")}`);

    type("needle");
    await advance(200);
    expect(screen.getByText("Failed to load files")).toBeTruthy();
    expect(screen.queryByText("No matches")).toBeNull();
    expect(screen.getByText(STORAGE_HEALTH_ERROR_MESSAGE)).toBeTruthy();
    expect(screen.queryByText(new RegExp(SECRET))).toBeNull();

    const retried = deferred();
    filesHandler = () => retried.promise;
    click("Retry");
    await advance(0);
    expect(screen.queryByText("Failed to load files")).toBeNull();
    expect(screen.queryByText("No matches")).toBeNull();

    await act(async () =>
      retried.resolve(filesPage({ offset: 0, limit: 50, state: "corrupt", q: "needle" })),
    );
    await advance(0);
    expect(screen.getByText("Row 0 for needle")).toBeTruthy();
    expect(searchInput().value).toBe("needle");
    expect(screen.getByRole("button", { name: "Remove State filter" })).toBeTruthy();
    expect(filesQueries().at(-1)).toEqual({ offset: 0, limit: 50, state: "corrupt", q: "needle" });
  });

  it("a later-page failure shows an error, and Retry loads that page", async () => {
    let failPage2 = true;
    filesHandler = (query) =>
      query.offset === 50 && failPage2 ? { error: { detail: SECRET } } : filesPage(query);
    await renderPanel("q=needle");

    click("Next page");
    await advance(200);
    expect(screen.getByText("Failed to load files")).toBeTruthy();
    expect(screen.queryByText("Row 0 for needle")).toBeNull();

    failPage2 = false;
    click("Retry");
    await advance(0);
    expect(screen.getByText("Row 50 for needle")).toBeTruthy();
    expect(screen.queryByText("Failed to load files")).toBeNull();
  });

  it("keeps cached rows with an error when a refresh fails, then Retry updates", async () => {
    await renderPanel("q=needle");
    filesHandler = () => ({ error: { detail: SECRET } });

    await act(async () => {
      await qc.refetchQueries({
        queryKey: qk.diagnostics.storage.list({ offset: 0, limit: 50, q: "needle" }),
      });
    });
    await advance(0);
    expect(screen.getByText("Failed to refresh files")).toBeTruthy();
    expect(screen.getByText("Row 0 for needle")).toBeTruthy();

    filesHandler = (query) => filesPage(query, [file("f-0", "Needle Restored")]);
    click("Retry");
    await advance(0);
    expect(screen.getByText("Needle Restored")).toBeTruthy();
    expect(screen.queryByText("Failed to refresh files")).toBeNull();
    expect(searchInput().value).toBe("needle");
  });

  it("a summary failure does not mark the list as failed", async () => {
    summaryHandler = () => ({ error: { detail: SECRET } });
    await renderPanel("q=needle");

    expect(screen.getByText("Failed to load storage")).toBeTruthy();
    expect(screen.getByText("Row 0 for needle")).toBeTruthy();
    expect(screen.queryByText("Failed to load files")).toBeNull();
  });
});
