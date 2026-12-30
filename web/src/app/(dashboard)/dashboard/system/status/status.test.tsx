// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";

import { STATUS_ERROR_MESSAGE, formatBytes } from "@/lib/status";
import { type ApiCall, stubApiFetch } from "@/test-utils/api-fetch";

const nav = vi.hoisted(() => ({
  pathname: "/dashboard/system/status",
  search: "",
  replace: vi.fn(),
}));

const userState = vi.hoisted(() => ({
  is_superuser: true,
}));

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  del: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({
    replace: nav.replace,
    push: vi.fn(),
    prefetch: vi.fn(),
  }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={typeof href === "string" ? href : "#"} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({
    user: { id: "user-1", is_superuser: userState.is_superuser },
    isLoading: false,
    refresh: () => undefined,
  }),
}));

vi.mock("@/components/dashboard-header", () => ({
  DashboardHeader: () => <div data-testid="dashboard-header" />,
}));

vi.mock("@/hooks/use-mobile", () => ({
  useIsMobile: () => false,
}));

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: mocks.toastError } }));

import { qk } from "@/lib/query-keys";

import SystemLayout from "../layout";
import StatusPage from "./page";
import { StatusSchedulerPanel } from "./scheduler-panel";

const SECRET = "super-secret-db-password";
const TABLE_TOTAL_BYTES = 1_048_576;

const storageSummary = {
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

const storageFiles = {
  items: [],
  total: 0,
  offset: 0,
  limit: 50,
};

function schedulerWorker(role: string, state: string, extra: Record<string, unknown> = {}) {
  return {
    role,
    state,
    owner_epoch: 1,
    observed_at: "2026-01-15T12:00:00Z",
    age_seconds: 0,
    error_class: null,
    stop_reason: null,
    ...extra,
  };
}

const schedulerSnap = {
  generated_at: "2026-01-15T12:00:00Z",
  tasks: [] as {
    task_name: string;
    display_name: string;
    broker: "background" | "interactive";
    cron: string | null;
    queued: number | null;
  }[],
  queue_background: null as number | null,
  queue_interactive: null as number | null,
  schedules_loaded: false,
  worker_health: {
    status: "ok" as "ok" | "unknown",
    published: true as boolean | null,
    stale_after_seconds: 45,
    db_now: "2026-01-15T12:00:00Z" as string | null,
    workers: [
      schedulerWorker("tasks", "healthy"),
      schedulerWorker("encode", "healthy"),
      schedulerWorker("preview", "healthy"),
    ] as ReturnType<typeof schedulerWorker>[] | null,
  },
};

const emptyDatabase = {
  generated_at: "2026-01-15T12:00:00Z",
  host: "db.internal",
  port: 5433,
  name: "mira_prod",
  user: "mira",
  server_version: "17.4",
  size_bytes: 4096,
  max_connections: 100,
  started_at: null,
  connections: [],
  pools: [],
  largest_tables: [],
};

const populatedDatabase = {
  ...emptyDatabase,
  started_at: "2026-01-15T12:00:00Z",
  connections: [{ state: "active", count: 3 }],
  largest_tables: [
    {
      name: "episode_file",
      total_bytes: TABLE_TOTAL_BYTES,
      table_bytes: 786_432,
      index_bytes: 262_144,
      estimated_rows: 42,
    },
  ],
  password: SECRET,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function ok(data: unknown) {
  return Promise.resolve({ data, error: undefined });
}

function fail(error: unknown = { detail: "unavailable" }) {
  return Promise.resolve({ data: undefined, error });
}

let api: ReturnType<typeof stubApiFetch>;

function callsTo(path: string) {
  return api.callsTo(`GET ${path}`);
}

type ApiResult = { data?: unknown; error?: unknown };

/** Route every request through `mocks.get` / `mocks.del`, which keep the old `{ data, error }` replies. */
function installFetch() {
  const dispatch = async (call: ApiCall) => {
    const handler = call.method === "DELETE" ? mocks.del : mocks.get;
    const result = (await handler(call.path, call)) as ApiResult | undefined;
    return result?.error === undefined
      ? { status: 200, body: result?.data }
      : { status: 500, body: result.error };
  };
  const routes = new Proxy({} as Record<string, (call: ApiCall) => ReturnType<typeof dispatch>>, {
    get: () => dispatch,
  });
  api = stubApiFetch(routes);
}

function stubApi(
  handlers: Record<string, () => Promise<{ data?: unknown; error?: unknown }>> = {},
) {
  mocks.get.mockImplementation((path: string) => {
    if (handlers[path]) return handlers[path]();
    if (path === "/api/v1/diagnostics/storage") return ok(storageSummary);
    if (path === "/api/v1/diagnostics/storage/files") return ok(storageFiles);
    if (path === "/api/v1/diagnostics/scheduler") return ok(schedulerSnap);
    if (path === "/api/v1/diagnostics/database") return ok(emptyDatabase);
    return ok({});
  });
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <SystemLayout>
        <StatusPage />
      </SystemLayout>
    </QueryClientProvider>,
  );
}

function identityLabel() {
  return /mira@db\.internal:5433\/mira_prod/;
}

function tab(name: string) {
  return screen.getByRole("tab", { name });
}

beforeEach(() => {
  userState.is_superuser = true;
  nav.search = "";
  nav.replace.mockReset();
  mocks.get.mockReset();
  mocks.del.mockReset();
  mocks.toastError.mockReset();
  installFetch();
  vi.spyOn(console, "error").mockImplementation(() => {});
  stubApi();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("StatusPage", () => {
  it("has tabs without a page title or subtitle", () => {
    renderPage();
    expect(screen.queryByRole("heading", { name: "Status" })).toBeNull();
    expect(
      screen.queryByText("Read-only storage, database, and scheduler snapshot for operators."),
    ).toBeNull();
    expect(tab("Storage")).toBeTruthy();
    expect(tab("Database")).toBeTruthy();
    expect(tab("Scheduled Tasks")).toBeTruthy();
  });

  it("denies non-superusers without a tab list", () => {
    userState.is_superuser = false;
    renderPage();
    expect(screen.getByText("Admin access required")).toBeTruthy();
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.queryByRole("tab", { name: "Storage" })).toBeNull();
    expect(callsTo("/api/v1/diagnostics/database")).toHaveLength(0);
    expect(callsTo("/api/v1/diagnostics/storage")).toHaveLength(0);
  });

  it("defaults superusers to the Storage tab when tab is omitted", async () => {
    renderPage();
    expect(tab("Storage").getAttribute("aria-selected")).toBe("true");
    expect(tab("Database").getAttribute("aria-selected")).toBe("false");
    await waitFor(() => {
      expect(callsTo("/api/v1/diagnostics/storage").length).toBeGreaterThan(0);
    });
    expect(await screen.findByText(/Integrity audit off/)).toBeTruthy();
  });

  it("opens Database from ?tab=database", async () => {
    nav.search = "tab=database";
    renderPage();
    expect(tab("Database").getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText(identityLabel())).toBeTruthy();
  });

  it("opens Scheduled Tasks from ?tab=scheduler", async () => {
    nav.search = "tab=scheduler";
    renderPage();
    expect(tab("Scheduled Tasks").getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText(/Cron-scheduled background work/)).toBeTruthy();
  });

  it("does not fetch database on Storage; storage still fetches without enabled", async () => {
    renderPage();
    await waitFor(() => {
      expect(callsTo("/api/v1/diagnostics/storage").length).toBeGreaterThan(0);
    });
    expect(callsTo("/api/v1/diagnostics/database")).toHaveLength(0);
  });

  it("shows database loading copy while the snapshot is in flight", async () => {
    nav.search = "tab=database";
    const pending = deferred<{ data?: unknown; error?: unknown }>();
    stubApi({
      "/api/v1/diagnostics/database": () => pending.promise,
    });
    renderPage();
    expect(await screen.findByText("Loading database…")).toBeTruthy();
    pending.resolve({ data: emptyDatabase, error: undefined });
    await waitFor(() => {
      expect(screen.queryByText("Loading database…")).toBeNull();
    });
  });

  it("shows STATUS_ERROR_MESSAGE and Retry refetches the database", async () => {
    nav.search = "tab=database";
    stubApi({
      "/api/v1/diagnostics/database": () => fail(),
    });
    renderPage();
    expect(await screen.findByText(STATUS_ERROR_MESSAGE)).toBeTruthy();
    expect(callsTo("/api/v1/diagnostics/database")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => {
      expect(callsTo("/api/v1/diagnostics/database")).toHaveLength(2);
    });
  });

  it("shows an empty tables state", async () => {
    nav.search = "tab=database";
    renderPage();
    expect(await screen.findByText("No table sizes")).toBeTruthy();
  });

  it("renders populated identity and table bytes without credentials", async () => {
    nav.search = "tab=database";
    stubApi({
      "/api/v1/diagnostics/database": () => ok(populatedDatabase),
    });
    renderPage();
    expect(await screen.findByText(identityLabel())).toBeTruthy();
    expect(screen.getByText("episode_file")).toBeTruthy();
    expect(screen.getByText(formatBytes(TABLE_TOTAL_BYTES))).toBeTruthy();
    expect(screen.queryByText(SECRET)).toBeNull();
    expect(screen.queryByText(/password/i)).toBeNull();
  });
});

function renderSchedulerPanel(enabled: boolean) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  const view = render(
    <QueryClientProvider client={qc}>
      <StatusSchedulerPanel enabled={enabled} />
    </QueryClientProvider>,
  );
  return Object.assign(view, { qc });
}

function schedulerInterval(qc: QueryClient): number | false | undefined {
  const query = qc.getQueryCache().find({ queryKey: qk.diagnostics.scheduler() });
  expect(query).toBeTruthy();
  const { refetchInterval } = query!.options as { refetchInterval?: number | false };
  return refetchInterval;
}

function statCardText(title: string): string {
  const card = screen.getByText(title).closest("[data-slot='card']");
  expect(card).toBeTruthy();
  return card?.textContent ?? "";
}

describe("scheduler worker health", () => {
  it("polls every 15 seconds only while enabled", async () => {
    vi.useFakeTimers();
    try {
      const enabledView = renderSchedulerPanel(true);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(callsTo("/api/v1/diagnostics/scheduler")).toHaveLength(1);
      expect(schedulerInterval(enabledView.qc)).toBe(15_000);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(14_999);
      });
      expect(callsTo("/api/v1/diagnostics/scheduler")).toHaveLength(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(callsTo("/api/v1/diagnostics/scheduler")).toHaveLength(2);
      enabledView.unmount();

      api.calls.length = 0;
      const disabledView = renderSchedulerPanel(false);
      expect(schedulerInterval(disabledView.qc)).toBe(false);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(callsTo("/api/v1/diagnostics/scheduler")).toHaveLength(0);
      disabledView.unmount();
    } finally {
      vi.useRealTimers();
    }
  });

  it("selects text from the server state, not the browser clock or age", async () => {
    nav.search = "tab=scheduler";
    const fresh = new Date().toISOString();
    stubApi({
      "/api/v1/diagnostics/scheduler": () =>
        ok({
          ...schedulerSnap,
          worker_health: {
            status: "ok",
            published: true,
            stale_after_seconds: 45,
            db_now: fresh,
            workers: [
              schedulerWorker("interactive_receiver", "healthy", {
                owner_epoch: 11,
                observed_at: "2010-01-01T00:00:00Z",
                age_seconds: 999,
              }),
              schedulerWorker("background_receiver", "stale", {
                owner_epoch: 22,
                observed_at: fresh,
                age_seconds: 0,
              }),
              schedulerWorker("cron", "starting", {
                owner_epoch: 33,
                observed_at: "2010-01-01T00:00:00Z",
                age_seconds: 999,
              }),
              schedulerWorker("encode", "failed", {
                owner_epoch: 44,
                error_class: "RuntimeError",
              }),
              schedulerWorker("preview", "stopped", {
                owner_epoch: 55,
                stop_reason: "leadership_lost",
              }),
            ],
          },
        }),
    });
    renderPage();
    expect(await screen.findByText("Running. Last observation is within 45 seconds.")).toBeTruthy();
    expect(
      screen.getByText("No observation within 45 seconds. This is not a recorded stop or failure."),
    ).toBeTruthy();
    expect(
      screen.getByText("Started by the scheduler leader. It has not reported running."),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Stopped unexpectedly. Error class: RuntimeError. This is the exception class, not the error text.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Stopped because this process lost the scheduler lock. This is not a worker failure.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Stopped. The stop reason was not recorded.")).toBeNull();
    expect(screen.getByText("Epoch 11")).toBeTruthy();
    expect(screen.getByText("Epoch 22")).toBeTruthy();
    expect(screen.getByText("Epoch 55")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /start scheduler|stop scheduler/i })).toBeNull();
  });

  it("shows the unknown report when worker health is absent and still shows queues", async () => {
    nav.search = "tab=scheduler";
    stubApi({
      "/api/v1/diagnostics/scheduler": () =>
        ok({
          generated_at: schedulerSnap.generated_at,
          tasks: [],
          queue_background: null,
          queue_interactive: null,
          schedules_loaded: false,
        }),
    });
    renderPage();
    expect(
      await screen.findByText(
        "Worker health is unknown because the database read failed. This is not a healthy scheduler and it is not zero workers.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Running. Last observation is within 45 seconds.")).toBeNull();
    expect(screen.getByText(/Cron-scheduled background work/)).toBeTruthy();
    expect(statCardText("Background queue")).toContain("—");
    expect(statCardText("Background queue")).not.toContain("0");
    expect(screen.getByText("No scheduled tasks")).toBeTruthy();
  });

  it("keeps queues and schedules when the health status is unknown", async () => {
    nav.search = "tab=scheduler";
    stubApi({
      "/api/v1/diagnostics/scheduler": () =>
        ok({
          ...schedulerSnap,
          tasks: [
            {
              task_name: "miramedia.scheduler_tasks.example:example_task",
              display_name: "Catalog task",
              broker: "background",
              cron: "0 * * * *",
              queued: null,
            },
          ],
          queue_background: null,
          queue_interactive: 0,
          worker_health: {
            status: "unknown",
            published: null,
            stale_after_seconds: 45,
            db_now: null,
            workers: null,
          },
        }),
    });
    renderPage();
    expect(await screen.findByText("Catalog task")).toBeTruthy();
    expect(
      screen.getByText(
        "Worker health is unknown because the database read failed. This is not a healthy scheduler and it is not zero workers.",
      ),
    ).toBeTruthy();
    expect(screen.queryByText("Running. Last observation is within 45 seconds.")).toBeNull();
    expect(statCardText("Background queue")).not.toContain("0");
    expect(statCardText("Interactive queue")).toContain("0");
  });

  it("shows unknown workers and null epochs when nothing is published", async () => {
    nav.search = "tab=scheduler";
    stubApi({
      "/api/v1/diagnostics/scheduler": () =>
        ok({
          ...schedulerSnap,
          worker_health: {
            status: "ok",
            published: false,
            stale_after_seconds: 45,
            db_now: "2026-01-15T12:00:00Z",
            workers: ["tasks", "encode", "preview"].map((role) =>
              schedulerWorker(role, "unknown", {
                owner_epoch: null,
                observed_at: null,
                age_seconds: null,
              }),
            ),
          },
        }),
    });
    renderPage();
    expect(await screen.findByText("No scheduler has published worker health.")).toBeTruthy();
    expect(
      screen.getAllByText("Unknown. No health has been published for this worker."),
    ).toHaveLength(3);
    expect(screen.getAllByText("Epoch —")).toHaveLength(3);
    expect(screen.getAllByText("Observed —")).toHaveLength(3);
    expect(screen.queryByText("Epoch 0")).toBeNull();
    expect(
      screen.queryByText(
        "Worker health is unknown because the database read failed. This is not a healthy scheduler and it is not zero workers.",
      ),
    ).toBeNull();
    expect(screen.queryByText("Running. Last observation is within 45 seconds.")).toBeNull();
  });
});

const blockedRelease = {
  info_hash: "a".repeat(40),
  title: "Blocked test release",
  reason: "user_blocked",
  blocked_at: "2026-01-15T12:00:00Z",
};

function renderBlocked(
  handler: () => Promise<ApiResult> = () => ok([blockedRelease]),
  sources: () => Promise<ApiResult> = () =>
    ok({
      window_days: 7,
      sources: [{ source: "Archive", failures: 1, selected: 4 }],
      blocks: [
        {
          info_hash: blockedRelease.info_hash,
          observed_on: ["Archive", "Film catalog"],
          selected_from: ["Archive"],
        },
      ],
    }),
) {
  nav.search = "tab=blocked";
  stubApi({
    "/api/v1/torrents/blocks": handler,
    "/api/v1/torrents/blocks/sources": sources,
  });
  return renderPage();
}

async function openUnblock() {
  fireEvent.click(await screen.findByRole("button", { name: "Unblock" }));
  return screen.findByRole("dialog");
}

describe("blocked release safety", () => {
  it("keeps unblock confirmation available if the optional source report fails", async () => {
    renderBlocked(undefined, () => fail());
    const dialog = await openUnblock();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Unblock" })).toBeTruthy();
    expect(mocks.del.mock.calls).toHaveLength(0);
  });

  it("removes the displayed release only after confirmation succeeds", async () => {
    let rows = [blockedRelease];
    mocks.del.mockImplementation(async () => {
      rows = [];
      return { error: undefined };
    });
    renderBlocked(() => ok(rows));
    const dialog = await openUnblock();
    expect(screen.getAllByText(blockedRelease.title).length).toBeGreaterThan(0);
    expect(mocks.del.mock.calls).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.queryByText(blockedRelease.title)).toBeNull());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.callsTo(`DELETE /api/v1/torrents/blocks/${blockedRelease.info_hash}`)).toHaveLength(
      1,
    );
  });

  it("preserves the row and confirmation on failure and permits retry", async () => {
    let rows = [blockedRelease];
    mocks.del.mockResolvedValueOnce({ error: { detail: [{ msg: "invalid" }] } });
    mocks.del.mockImplementationOnce(async () => {
      rows = [];
      return { error: undefined };
    });
    renderBlocked(() => ok(rows));
    const dialog = await openUnblock();
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(mocks.toastError).toHaveBeenCalledWith("Failed to unblock release"));
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getAllByText(blockedRelease.title).length).toBeGreaterThan(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.queryByText(blockedRelease.title)).toBeNull());
  });

  it("prevents duplicate submission and dismissal while deletion is pending", async () => {
    const pending = deferred<{ error?: unknown }>();
    mocks.del.mockReturnValue(pending.promise);
    renderBlocked();
    const dialog = await openUnblock();
    const confirm = within(dialog).getByRole("button", { name: "Confirm" });
    fireEvent.click(confirm);
    await waitFor(() => expect(confirm.hasAttribute("disabled")).toBe(true));
    expect(within(dialog).getByRole("button", { name: "Cancel" }).hasAttribute("disabled")).toBe(
      true,
    );
    fireEvent.click(confirm);
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getAllByText(blockedRelease.title).length).toBeGreaterThan(0);
    expect(mocks.del.mock.calls).toHaveLength(1);
    pending.resolve({ error: { detail: "Try again" } });
    await waitFor(() => expect(confirm.hasAttribute("disabled")).toBe(false));
  });

  it("does not fetch blocked releases off-tab or for non-superusers", async () => {
    const view = renderPage();
    await screen.findByText(/Integrity audit off/);
    expect(callsTo("/api/v1/torrents/blocks")).toHaveLength(0);
    expect(callsTo("/api/v1/torrents/blocks/sources")).toHaveLength(0);
    view.unmount();
    userState.is_superuser = false;
    renderBlocked();
    expect(screen.getByText("Admin access required")).toBeTruthy();
    expect(callsTo("/api/v1/torrents/blocks")).toHaveLength(0);
    expect(callsTo("/api/v1/torrents/blocks/sources")).toHaveLength(0);
  });

  it("recovers from a failed list query when the operator retries", async () => {
    let failed = true;
    renderBlocked(() => (failed ? fail() : ok([blockedRelease])));
    await screen.findByText(STATUS_ERROR_MESSAGE);
    failed = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(blockedRelease.title)).toBeTruthy();
  });
});

const ignoredPath = {
  id: "4e261573-3262-48b0-9461-0e47402ce704",
  path: "/media/tv/Ignore this folder/season 1",
  created_at: "2026-01-15T12:00:00Z",
};

function renderIgnored(
  handler: () => Promise<{ data?: unknown; error?: unknown }> = () => ok([ignoredPath]),
) {
  nav.search = "tab=ignored";
  stubApi({ "/api/v1/imports/ignored": handler });
  return renderPage();
}

async function openStopIgnoring() {
  fireEvent.click(await screen.findByRole("button", { name: "Stop ignoring" }));
  return screen.findByRole("dialog");
}

describe("ignored import safety", () => {
  it("removes the displayed path only after confirmation, using its UUID", async () => {
    let rows = [ignoredPath];
    mocks.del.mockImplementation(async () => {
      rows = [];
      return { error: undefined };
    });
    renderIgnored(() => ok(rows));
    const dialog = await openStopIgnoring();
    expect(screen.getAllByText(ignoredPath.path).length).toBeGreaterThan(0);
    expect(mocks.del.mock.calls).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.queryByText(ignoredPath.path)).toBeNull());
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.callsTo(`DELETE /api/v1/imports/ignored/${ignoredPath.id}`)).toHaveLength(1);
  });

  it("cancel keeps the path ignored and displayed", async () => {
    renderIgnored();
    const dialog = await openStopIgnoring();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(screen.getByText(ignoredPath.path)).toBeTruthy();
    expect(mocks.del.mock.calls).toHaveLength(0);
  });

  it("preserves the row and confirmation on error and supports retry", async () => {
    let rows = [ignoredPath];
    mocks.del.mockResolvedValueOnce({ error: { detail: [{ msg: "invalid" }] } });
    mocks.del.mockImplementationOnce(async () => {
      rows = [];
      return { error: undefined };
    });
    renderIgnored(() => ok(rows));
    const dialog = await openStopIgnoring();
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(mocks.toastError).toHaveBeenCalledWith("Failed to update ignored paths"),
    );
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getAllByText(ignoredPath.path).length).toBeGreaterThan(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.queryByText(ignoredPath.path)).toBeNull());
  });

  it("prevents repeat submission and dismissal during a pending delete", async () => {
    const pending = deferred<{ error?: unknown }>();
    mocks.del.mockReturnValue(pending.promise);
    renderIgnored();
    const dialog = await openStopIgnoring();
    const confirm = within(dialog).getByRole("button", { name: "Confirm" });
    fireEvent.click(confirm);
    await waitFor(() => expect(confirm.hasAttribute("disabled")).toBe(true));
    expect(within(dialog).getByRole("button", { name: "Cancel" }).hasAttribute("disabled")).toBe(
      true,
    );
    fireEvent.click(confirm);
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getAllByText(ignoredPath.path).length).toBeGreaterThan(0);
    expect(mocks.del.mock.calls).toHaveLength(1);
    pending.resolve({ error: { detail: "Try again" } });
    await waitFor(() => expect(confirm.hasAttribute("disabled")).toBe(false));
  });

  it("does not fetch ignored paths off-tab or for non-superusers", async () => {
    const view = renderPage();
    await screen.findByText(/Integrity audit off/);
    expect(callsTo("/api/v1/imports/ignored")).toHaveLength(0);
    view.unmount();
    userState.is_superuser = false;
    renderIgnored();
    expect(screen.getByText("Admin access required")).toBeTruthy();
    expect(callsTo("/api/v1/imports/ignored")).toHaveLength(0);
  });

  it("recovers the ignored list after a failed query is retried", async () => {
    let failed = true;
    renderIgnored(() => (failed ? fail() : ok([ignoredPath])));
    await screen.findByText(STATUS_ERROR_MESSAGE);
    failed = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText(ignoredPath.path)).toBeTruthy();
  });
});
