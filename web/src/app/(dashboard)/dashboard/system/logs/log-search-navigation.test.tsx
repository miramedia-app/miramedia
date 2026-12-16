// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

// Mutable browser-history harness. `push`/`back`/`forward` update the stored
// URL and notify subscribers synchronously, so the page re-renders with the
// committed URL before the next timer advance — like a delivered navigation.
const nav = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  const state = {
    pathname: "/dashboard/system/logs",
    entries: [""],
    index: 0,
  };
  function commit() {
    for (const listener of listeners) listener();
  }
  return {
    state,
    get search() {
      return state.entries[state.index];
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    reset(search: string) {
      state.entries = [search];
      state.index = 0;
    },
    router: {
      push: (href: string) => {
        const url = new URL(href, "http://localhost");
        state.pathname = url.pathname;
        state.entries = [...state.entries.slice(0, state.index + 1), url.search.slice(1)];
        state.index = state.entries.length - 1;
        commit();
      },
      replace: () => {
        throw new Error("logs search must keep push history semantics");
      },
      back: () => {
        state.index -= 1;
        commit();
      },
      forward: () => {
        state.index += 1;
        commit();
      },
      prefetch: () => undefined,
    },
  };
});

const mocks = vi.hoisted(() => ({ get: vi.fn() }));

vi.mock("next/navigation", async () => {
  const React = await import("react");
  return {
    usePathname: () => React.useSyncExternalStore(nav.subscribe, () => nav.state.pathname),
    useRouter: () => nav.router,
    // A fresh object per render, like an unstable reference would be.
    useSearchParams: () =>
      new URLSearchParams(React.useSyncExternalStore(nav.subscribe, () => nav.search)),
  };
});

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("@/components/dashboard-header", () => ({
  DashboardHeader: () => <div data-testid="dashboard-header" />,
}));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

import { stubApiFetch } from "@/test-utils/api-fetch";

import LogsPage from "./page";

type LogQuery = Record<string, string | number>;

/** One synthetic entry whose message echoes the query the page requested. */
function logsResponse(query: LogQuery) {
  const echo = Object.entries(query)
    .map(([key, value]) => `${key}=${value}`)
    .sort()
    .join("&");
  return {
    body: {
      items: [
        {
          id: `log-${echo}`,
          timestamp: "2026-10-27T12:00:00Z",
          level: String(query.level ?? "INFO"),
          module: String(query.module ?? "miramedia.core"),
          message: `served ${echo}`,
          correlation_id: null,
          extra: null,
        },
      ],
      total: 500,
    },
  };
}

function lastQuery(): LogQuery {
  return mocks.get.mock.calls.at(-1)?.[0];
}

function requestedSearches(): (string | number | undefined)[] {
  return mocks.get.mock.calls.map((call) => call[0].search);
}

function currentParams() {
  return new URLSearchParams(nav.search);
}

function searchInput() {
  return screen.getByRole("combobox") as HTMLInputElement;
}

let queryClient: QueryClient;

function renderPage(initialSearch: string) {
  nav.reset(initialSearch);
  return render(
    <QueryClientProvider client={queryClient}>
      <LogsPage />
    </QueryClientProvider>,
  );
}

/**
 * Advance fake time, then settle in a second act: a navigation committed by a
 * fired timer only re-renders (and starts its fetch) when the first act exits,
 * and React Query's setTimeout(0) notify is clamped to 1ms like in Node.
 */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1);
  });
}

function type(value: string) {
  fireEvent.change(searchInput(), { target: { value } });
}

beforeEach(() => {
  vi.useFakeTimers();
  nav.state.pathname = "/dashboard/system/logs";
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  mocks.get.mockImplementation(async (query: LogQuery) => logsResponse(query));
  stubApiFetch({
    "GET /api/v1/system/logs": async (call) =>
      mocks.get(
        Object.fromEntries(
          [...call.query].map(([k, v]) => [k, k === "offset" || k === "limit" ? Number(v) : v]),
        ),
      ),
  });
  // jsdom has no matchMedia; report a desktop, fine-pointer viewport.
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  })) as unknown as typeof window.matchMedia;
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
  queryClient.clear();
  vi.useRealTimers();
  mocks.get.mockReset();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("logs debounced search navigation", () => {
  it("keeps a grouping change committed before the search delay fires", async () => {
    renderPage("offset=100&limit=20");
    await advance(0);

    type("timeout");
    await advance(100);
    fireEvent.click(screen.getByRole("button", { name: "None" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "Level" }));
    expect(currentParams().get("group")).toBe("level");

    await advance(400);

    const params = currentParams();
    expect(params.get("group")).toBe("level");
    expect(params.get("limit")).toBe("20");
    expect(params.get("search")).toBe("timeout");
    expect(params.has("offset")).toBe(false);
    expect(lastQuery()).toEqual({ offset: 0, limit: 20, search: "timeout" });
    expect(screen.getByText("served limit=20&offset=0&search=timeout")).toBeTruthy();
    // Grouped by level: the level group header is rendered.
    expect(screen.getByRole("button", { name: /INFO/ })).toBeTruthy();
  });

  it("keeps level and module filter changes committed before the search delay fires", async () => {
    renderPage("level=ERROR&offset=40&limit=20");
    await advance(0);

    type("disk");
    await advance(100);
    fireEvent.click(screen.getByRole("button", { name: "Remove Level filter" }));
    await advance(0);
    fireEvent.click(screen.getByTitle("Filter by module"));
    await advance(0);
    expect(currentParams().get("module")).toBe("miramedia.core");

    await advance(400);

    const params = currentParams();
    expect(params.has("level")).toBe(false);
    expect(params.get("module")).toBe("miramedia.core");
    expect(params.get("limit")).toBe("20");
    expect(params.get("search")).toBe("disk");
    expect(params.has("offset")).toBe(false);
    expect(lastQuery()).toEqual({
      offset: 0,
      limit: 20,
      module: "miramedia.core",
      search: "disk",
    });
    expect(
      screen.getByText("served limit=20&module=miramedia.core&offset=0&search=disk"),
    ).toBeTruthy();
  });

  it("restarts the delay after a page-size change and keeps the new size", async () => {
    renderPage("offset=100&limit=20&group=module");
    await advance(0);

    type("auth");
    await advance(300);
    fireEvent.click(screen.getByRole("button", { name: /Items:/ }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "100 per page" }));
    expect(currentParams().get("limit")).toBe("100");

    // The original deadline has passed; the restarted one has not.
    await advance(300);
    expect(currentParams().has("search")).toBe(false);
    expect(searchInput().value).toBe("auth");

    await advance(100);
    const params = currentParams();
    expect(params.get("search")).toBe("auth");
    expect(params.get("limit")).toBe("100");
    expect(params.get("group")).toBe("module");
    expect(params.has("offset")).toBe(false);
  });

  it("commits only the last draft of rapid typing, percent-safe", async () => {
    renderPage("limit=20&foo=bar");
    await advance(0);
    const pushesBefore = nav.state.entries.length;

    type("a");
    await advance(150);
    type("a&b");
    await advance(150);
    type("a&b=c %");
    await advance(400);

    expect(nav.state.entries.length).toBe(pushesBefore + 1);
    const params = currentParams();
    expect(params.get("search")).toBe("a&b=c %");
    expect(params.get("foo")).toBe("bar");
    expect(params.get("limit")).toBe("20");
    expect(requestedSearches()).toEqual([undefined, "a&b=c %"]);
  });

  it("removes search and offset on an emptied input, keeping other params", async () => {
    renderPage("level=ERROR&search=old&offset=100&limit=20&group=module&foo=bar");
    await advance(0);

    type("");
    await advance(400);

    expect(Object.fromEntries(currentParams())).toEqual({
      level: "ERROR",
      limit: "20",
      group: "module",
      foo: "bar",
    });
    expect(searchInput().value).toBe("");
  });

  it("clear button drops search and filters but keeps unrelated params", async () => {
    renderPage("level=ERROR&search=old&offset=100&limit=20&group=module&foo=bar");
    await advance(0);

    fireEvent.click(screen.getByLabelText("Clear"));
    await advance(400);

    expect(Object.fromEntries(currentParams())).toEqual({
      limit: "20",
      group: "module",
      foo: "bar",
    });
    expect(lastQuery()).toEqual({ offset: 0, limit: 20 });
  });

  it("lets back/forward to another search win over a pending draft", async () => {
    renderPage("search=alpha&limit=20");
    await advance(0);
    type("beta");
    await advance(400);
    expect(currentParams().get("search")).toBe("beta");

    type("gamma");
    await advance(200);
    act(() => nav.router.back());

    expect(currentParams().get("search")).toBe("alpha");
    expect(searchInput().value).toBe("alpha");
    const entries = [...nav.state.entries];
    await advance(1000);
    // The cancelled draft never pushes itself back into history.
    expect(nav.state.entries).toEqual(entries);
    expect(currentParams().get("search")).toBe("alpha");

    act(() => nav.router.forward());
    expect(searchInput().value).toBe("beta");
    await advance(1000);
    expect(nav.state.entries).toEqual(entries);
    expect(nav.state.index).toBe(entries.length - 1);
  });

  it("does not push for a deep link, and API delivery does not restart the delay", async () => {
    let deliver: () => void = () => undefined;
    mocks.get.mockImplementationOnce(
      (query: LogQuery) =>
        new Promise((resolve) => {
          deliver = () => resolve(logsResponse(query));
        }),
    );
    renderPage("search=warn&limit=20");
    await advance(1000);
    expect(nav.state.entries).toEqual(["search=warn&limit=20"]);

    type("warning");
    await advance(200);
    act(() => deliver());
    await advance(0);
    expect(screen.getByText("served limit=20&offset=0&search=warn")).toBeTruthy();

    await advance(200);
    expect(currentParams().get("search")).toBe("warning");
  });

  it("cancels the pending search on unmount", async () => {
    const { unmount } = renderPage("limit=20");
    await advance(0);

    type("late");
    await advance(200);
    unmount();
    await advance(1000);

    expect(nav.state.entries).toEqual(["limit=20"]);
  });
});
