// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

import type { Notification } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const nav = vi.hoisted(() => ({ search: "" }));
const features = vi.hoisted(() => ({ notifications: true, isError: false }));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/notifications",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({ user: { is_superuser: true } }),
}));

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({ notifications: features.notifications }),
  useFeaturesStatus: () => ({ isPending: false, isError: features.isError }),
}));

import NotificationsPage from "./page";

const BACKEND_DETAIL = "relation notifications does not exist";
const LIST = "GET /api/v1/notifications";
const UNREAD = "GET /api/v1/notifications/unread-count";

let unread = 0;
let api: ReturnType<typeof stubApiFetch>;

const ok = (notes: Notification[]) => () => ({ body: notes });
const httpError = () => ({ status: 500, body: { detail: BACKEND_DETAIL } });
const transportError = (): never => {
  throw new TypeError(BACKEND_DETAIL);
};

function note(id: string, message: string, read = false): Notification {
  return { id, message, read, category: "library", timestamp: "2026-10-27T12:00:00Z" };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

let qc: QueryClient;

function renderPage() {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <NotificationsPage />
    </QueryClientProvider>,
  );
}

async function refresh() {
  await act(() => qc.refetchQueries({ queryKey: ["notifications", "all"] }));
}

function retryButton() {
  return screen.getByRole("button", { name: "Retry" }) as HTMLButtonElement;
}

// The placeholder is dropped once a facet chip is active, so find the lone textbox.
function searchInput() {
  return screen.getByRole("combobox") as HTMLInputElement;
}

/** Click Retry against a pending request; returns the request handle. */
function startRetry() {
  const pending = deferred<ApiReply>();
  api.routes[LIST] = () => pending.promise;
  act(() => {
    fireEvent.click(retryButton());
  });
  return pending;
}

beforeEach(() => {
  nav.search = "";
  features.notifications = true;
  features.isError = false;
  api = stubApiFetch({ [LIST]: ok([]), [UNREAD]: () => ({ body: { unread } }) });
  unread = 0;
  // The fetch mutator logs non-2xx responses with console.error.
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  qc?.clear();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("notifications read failures", () => {
  it.each([
    ["HTTP error", httpError],
    ["transport rejection", transportError],
  ])("initial %s shows safe feedback and Retry restores rows", async (_label, fail) => {
    api.routes[LIST] = fail;
    renderPage();

    expect(await screen.findByText("Failed to load notifications")).toBeTruthy();
    expect(screen.queryByText("All caught up")).toBeNull();
    expect(screen.queryByText(BACKEND_DETAIL, { exact: false })).toBeNull();

    const pending = startRetry();
    // No rows: the in-flight read shows loading, never "All caught up".
    await waitFor(() => expect(screen.queryByText("Failed to load notifications")).toBeNull());
    expect(screen.queryByText("All caught up")).toBeNull();
    pending.resolve({ body: [note("1", "Import finished")] });

    expect(await screen.findByText("Import finished")).toBeTruthy();
    expect(screen.queryByText("Failed to load notifications")).toBeNull();
  });

  it("keeps cached rows visible on a failed refresh and Retry updates them", async () => {
    api.routes[LIST] = ok([note("1", "Disk nearly full")]);
    renderPage();
    expect(await screen.findByText("Disk nearly full")).toBeTruthy();

    api.routes[LIST] = httpError;
    await refresh();

    expect(await screen.findByText("Failed to refresh notifications")).toBeTruthy();
    expect(screen.getByText("Disk nearly full")).toBeTruthy();
    expect(screen.queryByText(BACKEND_DETAIL, { exact: false })).toBeNull();

    const pending = startRetry();
    await waitFor(() => expect(retryButton().disabled).toBe(true));
    expect(screen.getByText("Disk nearly full")).toBeTruthy();
    pending.resolve({
      body: [note("1", "Disk nearly full", true), note("2", "Disk cleaned up")],
    });

    expect(await screen.findByText("Disk cleaned up")).toBeTruthy();
    expect(screen.queryByText("Failed to refresh notifications")).toBeNull();
  });

  it("replaces a cached empty inbox with the error and restores it after Retry", async () => {
    api.routes[LIST] = ok([]);
    renderPage();
    expect(await screen.findByText("All caught up")).toBeTruthy();

    api.routes[LIST] = httpError;
    await refresh();

    expect(await screen.findByText("Failed to load notifications")).toBeTruthy();
    expect(screen.queryByText("All caught up")).toBeNull();

    const pending = startRetry();
    // Read in flight with no rows: neither the error nor a successful empty state.
    await waitFor(() => expect(screen.queryByText("Failed to load notifications")).toBeNull());
    expect(screen.queryByText("All caught up")).toBeNull();
    pending.resolve({ body: [] });

    expect(await screen.findByText("All caught up")).toBeTruthy();
    expect(screen.queryByText("Failed to load notifications")).toBeNull();
  });

  it("keeps search text and status facet across a failed refresh and Retry", async () => {
    nav.search = "f=state:unread";
    api.routes[LIST] = ok([
      note("1", "Disk nearly full"),
      note("2", "Backup done"),
      note("3", "Disk ok", true),
    ]);
    renderPage();
    expect(await screen.findByText("Disk nearly full")).toBeTruthy();
    expect(screen.queryByText("Disk ok")).toBeNull();

    act(() => {
      fireEvent.change(searchInput(), { target: { value: "disk" } });
    });
    await waitFor(() => expect(screen.queryByText("Backup done")).toBeNull());

    api.routes[LIST] = () => {
      throw new TypeError("Failed to fetch");
    };
    await refresh();
    expect(await screen.findByText("Failed to refresh notifications")).toBeTruthy();
    expect(screen.getByText("Disk nearly full")).toBeTruthy();

    const pending = startRetry();
    pending.resolve({
      body: [
        note("1", "Disk nearly full", true),
        note("4", "Disk failing"),
        note("5", "Backup failed"),
        note("6", "Disk replaced", true),
      ],
    });

    expect(await screen.findByText("Disk failing")).toBeTruthy();
    expect(screen.queryByText("Failed to refresh notifications")).toBeNull();
    expect(searchInput().value).toBe("disk");
    expect(screen.getByRole("button", { name: "Remove Status filter" })).toBeTruthy();
    expect(screen.queryByText("Disk nearly full")).toBeNull();
    expect(screen.queryByText("Backup failed")).toBeNull();
    expect(screen.queryByText("Disk replaced")).toBeNull();
  });

  it.each([
    [false, "Notifications disabled"],
    [true, "Features could not be loaded"],
  ])("features error=%s keeps the gated view and skips the inbox read", (featuresError, title) => {
    features.notifications = false;
    features.isError = featuresError;
    renderPage();

    expect(screen.getByText(title)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(api.callsTo(LIST)).toHaveLength(0);
  });
});

describe("notifications inbox", () => {
  it("loads the next page and marks all messages as read with one request", async () => {
    const rows = Array.from({ length: 101 }, (_, i) => note(String(i), `Message ${i}`));
    api.routes[LIST] = (call) => {
      const offset = Number(call.query.get("offset"));
      return { body: rows.slice(offset, offset + 100) };
    };
    api.routes["POST /api/v1/notifications/read-all"] = () => ({ status: 204 });
    unread = 101;
    renderPage();
    expect(await screen.findByText("Message 0")).toBeTruthy();

    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Load more" })).toBeNull());
    expect(api.callsTo(LIST).map((c) => c.query.get("offset"))).toEqual(["0", "100"]);

    act(() => {
      fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    });
    await waitFor(() => expect(api.callsTo("POST /api/v1/notifications/read-all")).toHaveLength(1));
  });
});
