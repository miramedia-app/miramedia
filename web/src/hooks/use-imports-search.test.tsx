// @vitest-environment jsdom
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import {
  QueryClient,
  QueryClientProvider,
  defaultScheduler,
  notifyManager,
} from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

type ListQuery = { tab: string; offset: number; limit: number; q?: string };
type ListResponse = { data?: unknown; error?: unknown };

const nav = vi.hoisted(() => {
  let search = "";
  const listeners = new Set<() => void>();
  return {
    get: () => search,
    set(next: string) {
      search = next;
      for (const l of listeners) l();
    },
    subscribe(l: () => void) {
      listeners.add(l);
      return () => listeners.delete(l);
    },
  };
});

const mocks = vi.hoisted(() => ({
  list: vi.fn(),
}));

vi.mock("next/navigation", async () => {
  const React = await import("react");
  return {
    usePathname: () => "/dashboard/imports",
    useRouter: () => ({
      replace: (url: string) => nav.set(url.split("?")[1] ?? ""),
      push: vi.fn(),
      prefetch: vi.fn(),
    }),
    useSearchParams: () => {
      const search = React.useSyncExternalStore(nav.subscribe, nav.get);
      return React.useMemo(() => new URLSearchParams(search), [search]);
    },
  };
});
vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));
vi.mock("@/hooks/use-event-stream", () => ({ useEventStream: vi.fn() }));
vi.mock("sonner", () => ({
  toast: {
    loading: vi.fn(),
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    warning: vi.fn(),
    dismiss: vi.fn(),
  },
}));

import ImportsPage from "@/app/(dashboard)/dashboard/imports/page";
import { useEventStream } from "@/hooks/use-event-stream";
// DataList commits search, filter and page edits to the URL after this delay.
const URL_WRITE_MS = 200;
import { IMPORTS_SSE_COALESCE_MS } from "@/hooks/use-imports-queue-observation";
import type { ImportItem } from "@/lib/imports";
import { stubApiFetch, type ApiCall } from "@/test-utils/api-fetch";

type Corpus = {
  folds: { name: string; input: number[]; output: number[] }[];
  queries: { name: string; raw: string | null; needle: string | null }[];
  matches: { name: string; item: ImportItem; q: string; expected: boolean }[];
};

const corpus: Corpus = JSON.parse(
  readFileSync(
    resolve(import.meta.dirname, "../../../tests/fixtures/import_queue_search_cases.json"),
    "utf8",
  ),
);

/** The browser rule the server must reproduce: ECMA trim + toLowerCase. */
function needleOf(raw: string | null): string | null {
  return (raw ?? "").trim().toLowerCase() || null;
}

/**
 * The former client matcher, kept as the JavaScript oracle: a lowercased
 * needle is a substring of one of the row's two fields.
 */
function importSearchMatch(it: ImportItem, q: string): boolean {
  switch (it.kind) {
    case "torrent":
      return (
        it.entry.torrent_title.toLowerCase().includes(q) ||
        (it.entry.media?.media_name ?? "").toLowerCase().includes(q)
      );
    case "media":
      return it.media_name.toLowerCase().includes(q) || it.torrent_title.toLowerCase().includes(q);
    case "integrity":
      return (
        it.mismatch.media_title.toLowerCase().includes(q) ||
        (it.mismatch.path ?? "").toLowerCase().includes(q)
      );
    default:
      return (
        it.result.detected_name.toLowerCase().includes(q) ||
        it.result.directory.toLowerCase().includes(q)
      );
  }
}

describe("shared search corpus against the browser oracle", () => {
  it.each(corpus.folds)("folds $name like the server fixture", ({ input, output }) => {
    const folded = needleOf(String.fromCodePoint(...input));
    expect([...(folded ?? "")].map((ch) => ch.codePointAt(0))).toEqual(output);
  });

  it.each(corpus.queries)("normalizes query: $name", ({ raw, needle }) => {
    expect(needleOf(raw)).toBe(needle);
  });

  it.each(corpus.matches)("importSearchMatch: $name", ({ item, q, expected }) => {
    const needle = needleOf(q);
    expect(needle === null || importSearchMatch(item, needle)).toBe(expected);
  });
});

// ---- the imports page against a paged, server-filtered list -----------------

const WORDS = ["alpha", "beta", "gamma"];

function scanRow(name: string): ImportItem {
  return {
    kind: "scan",
    id: `/lib/${name}`,
    result: {
      directory: `/lib/${name}`,
      detected_name: name,
      detected_year: null,
      media_type_hint: null,
      library_name: "lib",
      size_bytes: 0,
      file_count: 0,
      files: [],
      imported_name: null,
      imported_media_id: null,
      imported_media_type: null,
      import_error: null,
      status: "pending",
      candidates: [],
      provider_candidates: [],
    },
  };
}

/**
 * State owned by the running test. Vitest does not stop a test that times
 * out, so every awaited helper checks its own test's signal once its act()
 * settles, and afterEach waits for that act() before tearing down.
 */
type TestRun = {
  signal: AbortSignal;
  rows: ImportItem[];
  queryClient?: QueryClient;
  openAct: Promise<unknown>;
};

let run: TestRun;

/** Server stand-in: filters with the oracle, then pages. */
function serve(query: ListQuery): ListResponse {
  const { rows } = run;
  const needle = needleOf(query.q ?? null);
  const matched = needle ? rows.filter((r) => importSearchMatch(r, needle)) : rows;
  return {
    data: {
      items: matched.slice(query.offset, query.offset + query.limit),
      total: matched.length,
      offset: query.offset,
      limit: query.limit,
    },
  };
}

function deferred() {
  let resolve!: (value: ListResponse) => void;
  const promise = new Promise<ListResponse>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

const IMPORTS = "GET /api/v1/imports";
let api: ReturnType<typeof stubApiFetch>;

function listQueryOf(call: ApiCall): ListQuery {
  const q = call.query.get("q");
  return {
    tab: call.query.get("tab")!,
    offset: Number(call.query.get("offset")),
    limit: Number(call.query.get("limit")),
    ...(q === null ? {} : { q }),
  };
}

function listCalls(): ListQuery[] {
  return api.callsTo(IMPORTS).map(listQueryOf);
}

function lastSignal(): AbortSignal {
  const calls = api.callsTo(IMPORTS);
  return calls[calls.length - 1]!.signal as AbortSignal;
}

async function inAct(fn: () => Promise<unknown>) {
  const own = run;
  // act() returns a thenable without catch().
  const scope = Promise.resolve(
    act(async () => {
      await fn();
    }),
  );
  own.openAct = scope.catch(() => {});
  await scope;
  own.signal.throwIfAborted();
}

/** Advance fake time; query notifications run as microtasks (see beforeAll). */
function flush(ms = 0) {
  return inAct(() => vi.advanceTimersByTimeAsync(ms));
}

async function navigate(search: string) {
  await inAct(async () => nav.set(search));
  await flush();
}

function searchInput(): HTMLInputElement {
  // The placeholder is hidden while filter chips are present.
  return screen.getAllByRole("combobox")[0] as HTMLInputElement;
}

async function typeSearch(text: string) {
  fireEvent.change(searchInput(), { target: { value: text } });
  await flush();
}

/** Names of the visible scan rows, in display order. */
function visibleNames(): string[] {
  return screen
    .queryAllByRole("row")
    .map((row) => row.textContent ?? "")
    .flatMap((text) => text.match(/(alpha|beta|gamma|zeta)-\d{3}/g) ?? []);
}

function footer(): string {
  return screen.getByText(/^Showing/).textContent ?? "";
}

function groupHeaders(): string[] {
  return screen
    .queryAllByRole("button", { expanded: true })
    .map((b) => b.textContent ?? "")
    .filter((t) => /^(Review|Retry|Done)/.test(t));
}

async function renderPage(search = "") {
  nav.set(search);
  run.queryClient = new QueryClient({
    // Match the app provider: a 60s default staleTime must not hide refreshes.
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, staleTime: 60_000 } },
  });
  render(
    <QueryClientProvider client={run.queryClient}>
      <ImportsPage />
    </QueryClientProvider>,
  );
  await flush();
}

describe("imports page server search", () => {
  // TanStack batches notifications on a zero-delay timer, which fake timers
  // defer by a tick; microtasks keep debounce timing exact in these tests.
  beforeAll(() => notifyManager.setScheduler(queueMicrotask));
  afterAll(() => notifyManager.setScheduler(defaultScheduler));

  beforeEach(({ signal }) => {
    run = {
      signal,
      rows: Array.from({ length: 120 }, (_, i) =>
        scanRow(`${WORDS[i % 3]}-${String(i + 1).padStart(3, "0")}`),
      ),
      openAct: Promise.resolve(),
    };
    vi.useFakeTimers();
    vi.mocked(useEventStream).mockClear();
    mocks.list.mockReset();
    mocks.list.mockImplementation(async (query: ListQuery) => serve(query));
    api = stubApiFetch({
      [IMPORTS]: async (call) => {
        const res = await mocks.list(listQueryOf(call));
        return res.error ? { status: 500, body: res.error } : { body: res.data };
      },
      "GET /api/v1/imports/counts": () => ({
        body: { review: 120, retry: 0, done: 0, all: 120, importing: 0, import_total: 0 },
      }),
      "GET /api/v1/imports/scan/status": () => ({
        body: {
          state: "idle",
          started_at: null,
          finished_at: null,
          items_found: 0,
          last_error: null,
        },
      }),
    });
  });

  afterEach(async () => {
    await run.openAct;
    cleanup();
    run.queryClient?.clear();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** Requests carrying search text `q`. */
  function callsFor(q: string): ListQuery[] {
    return listCalls().filter((c) => c.q === q);
  }

  it("commits new text with page 1 in one request after the debounce", async () => {
    await renderPage("p=2");
    expect(listCalls()).toEqual([{ tab: "all", offset: 50, limit: 50 }]);

    await typeSearch(" A-0 ");
    await flush(URL_WRITE_MS - 1);
    expect(listCalls()).toHaveLength(1);

    await flush(1);
    expect(listCalls().slice(1)).toEqual([{ tab: "all", offset: 0, limit: 50, q: "A-0" }]);
    expect(nav.get()).toBe("q=+A-0+");
    // The footer shows the filtered total, not the tab count.
    expect(footer()).toBe("Showing 1–50 of 99");
    expect(searchInput().value).toBe(" A-0 ");

    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await flush(URL_WRITE_MS);
    expect(callsFor("A-0").at(-1)).toEqual({ tab: "all", offset: 50, limit: 50, q: "A-0" });
  });

  it("paging while new text is pending pages the new text, never the old text", async () => {
    await renderPage("q=a-&p=2");
    await typeSearch("a-0");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await flush(URL_WRITE_MS);

    expect(listCalls().slice(1)).toEqual([{ tab: "all", offset: 50, limit: 50, q: "a-0" }]);
    expect(footer()).toBe("Showing 51–99 of 99");

    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    await flush(URL_WRITE_MS);
    expect(footer()).toBe("Showing 1–50 of 99");
    expect(visibleNames()[0]).toBe("alpha-001");
  });

  it("filters the first request of a deep link with q and page", async () => {
    await renderPage("q=a-&p=2");
    expect(listCalls()).toEqual([{ tab: "all", offset: 50, limit: 50, q: "a-" }]);
    expect(searchInput().value).toBe("a-");
    expect(footer()).toBe("Showing 51–100 of 120");
  });

  it("caps a deep-linked page size above the server limit in the request and the footer", async () => {
    run.rows = Array.from({ length: 450 }, (_, i) =>
      scanRow(`alpha-${String(i + 1).padStart(3, "0")}`),
    );
    await renderPage("ps=500&p=2");

    expect(listCalls()).toEqual([{ tab: "all", offset: 200, limit: 200 }]);
    expect(footer()).toBe("Showing 201–400 of 450");
    expect(screen.getByRole("button", { name: /^Items:/ }).textContent).toBe("Items: 200");
  });

  it("applies a navigated search and page together and keeps the page in the URL", async () => {
    await renderPage("q=alpha&p=2&ps=10");
    expect(listCalls()).toEqual([{ tab: "all", offset: 10, limit: 10, q: "alpha" }]);

    await navigate("q=beta&p=3&ps=10");
    await flush(1000);
    expect(listCalls().slice(1)).toEqual([{ tab: "all", offset: 20, limit: 10, q: "beta" }]);
    expect(nav.get()).toBe("q=beta&p=3&ps=10");
    expect(searchInput().value).toBe("beta");
    expect(footer()).toBe("Showing 21–30 of 40");

    await navigate("q=alpha&p=2&ps=10");
    await flush(1000);
    expect(
      listCalls()
        .slice(2)
        .every((c) => c.q === "alpha" && c.offset === 10),
    ).toBe(true);
    expect(nav.get()).toBe("q=alpha&p=2&ps=10");
    expect(footer()).toBe("Showing 11–20 of 40");
  });

  it("starts a cached shorter tab at page 1, never at the old offset", async () => {
    // The facet picker (Base UI popup) needs layout APIs jsdom lacks.
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    HTMLElement.prototype.scrollIntoView ??= () => {};
    const doneRows = run.rows.slice(0, 60);
    mocks.list.mockImplementation(async (query: ListQuery) =>
      query.tab === "done"
        ? {
            data: {
              items: doneRows.slice(query.offset, query.offset + query.limit),
              total: doneRows.length,
              offset: query.offset,
              limit: query.limit,
            },
          }
        : serve(query),
    );
    await renderPage("f=bucket%3ADone");
    await navigate("p=3");
    expect(footer()).toBe("Showing 101–120 of 120");

    const before = listCalls().length;
    fireEvent.focus(searchInput());
    await flush();
    fireEvent.click(screen.getByRole("option", { name: "Status" }));
    await flush();
    fireEvent.click(screen.getByRole("option", { name: "Done" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await flush(URL_WRITE_MS);
    expect(nav.get()).toBe("f=bucket%3ADone");
    // The cached first Done page renders at once; staleTime 0 refetches it.
    expect(
      listCalls()
        .slice(before)
        .every((c) => c.tab === "done" && c.offset === 0),
    ).toBe(true);
    expect(footer()).toBe("Showing 1–50 of 60");
  });

  it("a navigated page past the end of a shorter tab snaps to its last page", async () => {
    const doneRows = run.rows.slice(0, 60);
    mocks.list.mockImplementation(async (query: ListQuery) =>
      query.tab === "done"
        ? {
            data: {
              items: doneRows.slice(query.offset, query.offset + query.limit),
              total: doneRows.length,
              offset: query.offset,
              limit: query.limit,
            },
          }
        : serve(query),
    );
    await renderPage("p=3");
    const before = listCalls().length;

    await navigate("p=3&f=bucket%3ADone");
    await flush(URL_WRITE_MS);
    expect(listCalls().slice(before)).toEqual([
      { tab: "done", offset: 100, limit: 50 },
      { tab: "done", offset: 50, limit: 50 },
    ]);
    expect(nav.get()).toBe("p=2&f=bucket%3ADone");
    expect(footer()).toBe("Showing 51–60 of 60");
  });

  it("returns to page 1 in the same commit when a local kind filter changes on page 2", async () => {
    // The facet picker (Base UI popup) needs layout APIs jsdom lacks.
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    HTMLElement.prototype.scrollIntoView ??= () => {};
    run.rows = [
      {
        kind: "integrity",
        id: "integrity:show:00000000-0000-0000-0000-0000000000aa",
        mismatch: {
          file_id: "00000000-0000-0000-0000-0000000000aa",
          media_type: "show",
          media_title: "Mismatch Show",
          episode: "S01E01",
          path: "/lib/mismatch.mkv",
          quality: 2,
          variant_tag: "",
          import_error: "sha1 mismatch",
          detected_at: "2026-07-01T00:00:00Z",
        },
      },
      ...run.rows,
    ];
    await renderPage("p=2");
    expect(footer()).toBe("Showing 51–100 of 121");

    fireEvent.focus(searchInput());
    await flush();
    fireEvent.click(screen.getByRole("option", { name: "Type" }));
    await flush();
    fireEvent.click(screen.getByRole("option", { name: "Integrity" }));
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await flush(URL_WRITE_MS);
    expect(listCalls().at(-1)).toEqual({ tab: "all", offset: 0, limit: 50 });
    expect(screen.getByText("Mismatch Show")).toBeTruthy();
    expect(screen.queryByText("No matches")).toBeNull();
  });

  it("clamps search text to the server limit in code points, not UTF-16 units", async () => {
    await renderPage();
    await typeSearch("😀".repeat(201));
    await flush(URL_WRITE_MS);
    expect(searchInput().value).toBe("😀".repeat(200));
    expect(listCalls().at(-1)).toEqual({
      tab: "all",
      offset: 0,
      limit: 50,
      q: "😀".repeat(200),
    });
  });

  it("coalesces rapid typing into one request and clears back to the unfiltered list", async () => {
    await renderPage();
    for (const text of ["b", "be", "bet", "beta"]) {
      await typeSearch(text);
      await flush(URL_WRITE_MS - 50);
    }
    await flush(50);
    expect(listCalls().slice(1)).toEqual([{ tab: "all", offset: 0, limit: 50, q: "beta" }]);
    expect(footer()).toBe("Showing 1–40 of 40");

    await typeSearch("");
    await flush(URL_WRITE_MS);
    // The unfiltered first page is cached but stale (staleTime 0): one refetch.
    expect(listCalls().slice(2)).toEqual([{ tab: "all", offset: 0, limit: 50 }]);
    expect(footer()).toBe("Showing 1–50 of 120");
  });

  it("cancels a superseded query and ignores its late response", async () => {
    await renderPage();
    const slow = deferred();
    mocks.list.mockImplementationOnce(() => slow.promise);
    await typeSearch("alpha");
    await flush(URL_WRITE_MS);
    const slowSignal = lastSignal();

    await typeSearch("beta");
    await flush(URL_WRITE_MS);
    expect(slowSignal.aborted).toBe(true);
    expect(visibleNames().every((n) => n.startsWith("beta-"))).toBe(true);

    slow.resolve(serve({ tab: "all", offset: 0, limit: 50, q: "alpha" }));
    await flush();
    expect(visibleNames().every((n) => n.startsWith("beta-"))).toBe(true);
    expect(footer()).toBe("Showing 1–40 of 40");
  });

  it("keeps rows only while paging the same query; a new query shows loading", async () => {
    await renderPage("q=a-");
    const firstPage = visibleNames();
    expect(firstPage).toHaveLength(50);

    const nextPage = deferred();
    mocks.list.mockImplementationOnce(() => nextPage.promise);
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await flush(URL_WRITE_MS);
    expect(visibleNames()).toEqual(firstPage);
    nextPage.resolve(serve({ tab: "all", offset: 50, limit: 50, q: "a-" }));
    await flush();
    expect(visibleNames()[0]).toBe("gamma-051");

    // New text keeps the current page until the debounce expires.
    await typeSearch("gamma");
    expect(visibleNames()[0]).toBe("gamma-051");
    const otherQuery = deferred();
    mocks.list.mockImplementationOnce(() => otherQuery.promise);
    await flush(URL_WRITE_MS);
    expect(visibleNames()).toEqual([]);
    otherQuery.resolve(serve({ tab: "all", offset: 0, limit: 50, q: "gamma" }));
    await flush();
    expect(visibleNames()[0]).toBe("gamma-003");
  });

  it.each([
    ["HTTP error", () => Promise.resolve({ error: { detail: "boom" } })],
    ["transport error", () => Promise.reject(new TypeError("Failed to fetch"))],
  ])("shows the error state on a %s and retries the same search", async (_label, fail) => {
    await renderPage();
    mocks.list.mockImplementationOnce(fail);
    await typeSearch("beta");
    await flush(URL_WRITE_MS);
    expect(screen.getByText("Imports could not be loaded")).toBeTruthy();
    expect(screen.queryByText("No matches")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await flush();
    expect(listCalls().slice(-2)).toEqual([
      { tab: "all", offset: 0, limit: 50, q: "beta" },
      { tab: "all", offset: 0, limit: 50, q: "beta" },
    ]);
    expect(visibleNames()).toHaveLength(40);
    expect(searchInput().value).toBe("beta");
  });

  it("keeps the search box editable on a search error and recovers when the query changes", async () => {
    await renderPage();
    mocks.list.mockImplementationOnce(() => Promise.reject(new TypeError("Failed to fetch")));
    await typeSearch("bet");
    await flush(URL_WRITE_MS);
    expect(screen.getByText("Imports could not be loaded")).toBeTruthy();
    const input = searchInput();
    expect(input.value).toBe("bet");

    await typeSearch("beta");
    await flush(URL_WRITE_MS);
    expect(searchInput()).toBe(input);
    expect(screen.queryByText("Imports could not be loaded")).toBeNull();
    expect(visibleNames()).toHaveLength(40);
  });

  it("suspends the kind filter and grouping while searching and restores them after", async () => {
    run.rows = [...run.rows.slice(0, 3)];
    await renderPage("f=kind%3Atorrent");
    // Page-local kind filter: no torrent rows on this page.
    expect(screen.getByText("No matches")).toBeTruthy();

    await typeSearch("beta");
    await flush(URL_WRITE_MS);
    expect(visibleNames()).toEqual(["beta-002"]);
    expect(groupHeaders()).toEqual([]);

    await typeSearch("");
    await flush(URL_WRITE_MS);
    expect(screen.getByText("No matches")).toBeTruthy();
  });

  it("groups the unfiltered page but not a search page", async () => {
    run.rows = [...run.rows.slice(0, 3)];
    await renderPage();
    expect(groupHeaders()).toHaveLength(1);
    await typeSearch("a");
    await flush(URL_WRITE_MS);
    expect(visibleNames()).toEqual(["alpha-001", "beta-002", "gamma-003"]);
    expect(groupHeaders()).toEqual([]);
    await typeSearch("");
    await flush(URL_WRITE_MS);
    expect(groupHeaders()).toHaveLength(1);
  });

  it("Group by None turns off the default grouping and keeps it off", async () => {
    run.rows = [...run.rows.slice(0, 3)];
    await renderPage();
    expect(groupHeaders()).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Status" }));
    await flush();
    fireEvent.click(screen.getByRole("menuitemradio", { name: "None" }));
    await flush(URL_WRITE_MS);
    expect(nav.get()).toBe("g=");
    expect(groupHeaders()).toEqual([]);
    expect(visibleNames()).toEqual(["alpha-001", "beta-002", "gamma-003"]);
    expect(screen.getByRole("button", { name: "None" })).toBeTruthy();
  });

  it("refreshes the visible search page once per event burst without fetching inactive pages", async () => {
    await renderPage();
    await typeSearch("beta");
    await flush(URL_WRITE_MS);
    expect(visibleNames()[0]).toBe("beta-002");
    const before = listCalls().length;

    run.rows = [scanRow("beta-000"), ...run.rows];
    const emit = (type: string, data: unknown) =>
      act(() => {
        vi.mocked(useEventStream).mock.lastCall![0].handlers[type](data, type);
      });
    emit("import.updated", { torrent_id: "t1" });
    emit("torrent.updated", { id: "t2" });
    emit("import.updated", {});
    await flush(IMPORTS_SSE_COALESCE_MS - 1);
    expect(listCalls()).toHaveLength(before);

    await flush(1);
    await flush(1);
    // Only the mounted search page refetches; the cached unfiltered page waits.
    expect(listCalls().slice(before)).toEqual([{ tab: "all", offset: 0, limit: 50, q: "beta" }]);
    expect(visibleNames()[0]).toBe("beta-000");
    expect(footer()).toBe("Showing 1–41 of 41");

    emit("torrent.refresh", null);
    await flush();
    expect(listCalls().slice(before + 1)).toEqual([
      { tab: "all", offset: 0, limit: 50, q: "beta" },
    ]);
  });
});
