// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { QueryProvider } from "@/components/providers/query-provider";
import { NOTIFICATION_DELIVERY_UNKNOWN } from "@/lib/status";

import { type ApiCall, type ApiReply, stubApiFetch } from "@/test-utils/api-fetch";
import { qk } from "@/lib/query-keys";

import { StatusNotificationsPanel } from "./notifications-panel";

const KEY = "GET /api/v1/diagnostics/notifications";

type Impl = (call: ApiCall) => ApiReply | Promise<ApiReply>;
let impl: Impl = () => ({ body: undefined });
let api: ReturnType<typeof stubApiFetch>;

function provider(providerId: string, delivery: string, extra: Record<string, unknown> = {}) {
  return {
    provider_id: providerId,
    configuration: "configured",
    delivery,
    attempted: delivery !== "unknown",
    stored_outcome: delivery === "unknown" ? null : "success",
    observed_at: delivery === "unknown" ? null : "2026-01-15T12:00:00Z",
    age_seconds: delivery === "unknown" ? null : 30,
    error_class: null,
    attempt_revision: delivery === "unknown" ? null : 4,
    revision_matches: delivery === "unknown" ? null : true,
    ...extra,
  };
}

function report(providers: ReturnType<typeof provider>[]) {
  return {
    status: "ok",
    native_inbox_records_external_delivery: false,
    stale_after_seconds: 900,
    db_now: "2026-01-15T12:00:30Z",
    settings_revision: 4,
    reader_revision: 4,
    reader_aligned: true,
    providers,
    suppression: { state: "unknown", observed_at: null, age_seconds: null },
  };
}

const unknownReport = {
  status: "unknown",
  native_inbox_records_external_delivery: false,
  stale_after_seconds: 900,
  db_now: null,
  settings_revision: null,
  reader_revision: null,
  reader_aligned: null,
  providers: null,
  suppression: null,
};

const acceptedReport = report([
  provider("email", "success"),
  provider("gotify", "unknown"),
  provider("ntfy", "unknown"),
  provider("pushover", "unknown"),
]);

function ok(data: unknown): ApiReply {
  return { status: 200, body: data };
}

function fail(detail: unknown = "unavailable"): ApiReply {
  return { status: 503, body: { detail } };
}

const calls = () => api.callsTo(KEY);

function renderPanel(enabled: boolean) {
  let qc: QueryClient | undefined;
  function CaptureClient() {
    qc = useQueryClient();
    return null;
  }
  const view = render(
    <QueryProvider>
      <CaptureClient />
      <StatusNotificationsPanel enabled={enabled} />
    </QueryProvider>,
  );
  expect(qc).toBeTruthy();
  return Object.assign(view, { qc: qc! });
}

function pollInterval(qc: QueryClient): number | false | undefined {
  const query = qc.getQueryCache().find({ queryKey: qk.diagnostics.notifications() });
  expect(query).toBeTruthy();
  const { refetchInterval } = query!.options as { refetchInterval?: number | false };
  return refetchInterval;
}

function providerItem(container: HTMLElement, providerId: string): HTMLElement {
  const item = container.querySelector<HTMLElement>(`[data-provider='${providerId}']`);
  expect(item).toBeTruthy();
  return item!;
}

beforeEach(() => {
  impl = () => ok(acceptedReport);
  api = stubApiFetch({ [KEY]: (call) => impl(call) });
  vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("notification delivery status panel", () => {
  it("polls every 5 seconds with an abort signal only while enabled", async () => {
    impl = () => ok(acceptedReport);
    vi.useFakeTimers();
    try {
      const enabledView = renderPanel(true);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(calls()).toHaveLength(1);
      expect(calls()[0].signal).toBeInstanceOf(AbortSignal);
      expect(pollInterval(enabledView.qc)).toBe(5_000);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4_999);
      });
      expect(calls()).toHaveLength(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(calls()).toHaveLength(2);
      enabledView.unmount();

      api.calls.length = 0;
      const disabledView = renderPanel(false);
      expect(pollInterval(disabledView.qc)).toBe(false);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(calls()).toHaveLength(0);
      disabledView.unmount();
    } finally {
      vi.useRealTimers();
    }
  });

  it("hides a cached accepted result when a later read fails", async () => {
    impl = () => ok(acceptedReport);
    const { container, qc } = renderPanel(true);
    await waitFor(() => {
      expect(within(providerItem(container, "email")).getByText("Adapter accepted")).toBeTruthy();
    });

    let failed = false;
    impl = () => {
      if (!failed) {
        failed = true;
        throw new TypeError("network down");
      }
      return new Promise<ApiReply>(() => {});
    };
    act(() => {
      void qc.refetchQueries({ queryKey: qk.diagnostics.notifications() });
    });

    expect(await screen.findByText("Failed to load notification delivery health")).toBeTruthy();
    expect(container.querySelector("[data-provider]")).toBeNull();
    expect(screen.queryByText("Adapter accepted")).toBeNull();
  });

  it("hides providers for an unknown report and re-reads on retry", async () => {
    let first = true;
    impl = () => {
      if (first) {
        first = false;
        return ok(unknownReport);
      }
      return ok(acceptedReport);
    };
    const { container } = renderPanel(true);

    expect(await screen.findByText(NOTIFICATION_DELIVERY_UNKNOWN, { exact: false })).toBeTruthy();
    expect(container.querySelector("[data-provider]")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(within(providerItem(container, "email")).getByText("Adapter accepted")).toBeTruthy();
    });
    expect(calls()).toHaveLength(2);
  });

  it("retries a failed first load", async () => {
    let first = true;
    impl = () => {
      if (first) {
        first = false;
        return fail();
      }
      return ok(acceptedReport);
    };
    const { container } = renderPanel(true);

    expect(await screen.findByText("Failed to load notification delivery health")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(providerItem(container, "email")).toBeTruthy();
    });
    expect(screen.queryByText("Failed to load notification delivery health")).toBeNull();
  });

  it("keeps stale and unknown distinct and badges from delivery, not stored outcome", async () => {
    impl = () =>
      ok({
        ...report([
          provider("email", "failure", {
            stored_outcome: "failure",
            error_class: "SMTPAuthenticationError",
          }),
          provider("gotify", "stale", { age_seconds: 1_200 }),
          provider("ntfy", "stale", { revision_matches: false, attempt_revision: 3 }),
          provider("pushover", "unknown", { configuration: "disabled" }),
        ]),
        suppression: { state: "stale", observed_at: "2026-01-15T11:00:00Z", age_seconds: 3_600 },
      });
    const { container } = renderPanel(true);

    const gotify = await waitFor(() => providerItem(container, "gotify"));
    expect(within(gotify).getByText("Stale")).toBeTruthy();
    expect(within(gotify).queryByText("Adapter accepted")).toBeNull();
    expect(within(gotify).getByText("Last adapter result: Adapter accepted")).toBeTruthy();

    const ntfy = providerItem(container, "ntfy");
    expect(within(ntfy).getByText("Stale")).toBeTruthy();
    expect(
      within(ntfy).getByText("Recorded under an older settings revision. Not judged current."),
    ).toBeTruthy();

    const pushover = providerItem(container, "pushover");
    expect(within(pushover).getByText("Disabled")).toBeTruthy();
    expect(within(pushover).queryByText("Unknown")).toBeNull();
    expect(within(pushover).queryByText("Stale")).toBeNull();

    const email = providerItem(container, "email");
    expect(within(email).getByText("Adapter failed")).toBeTruthy();
    expect(within(email).getByText("SMTPAuthenticationError")).toBeTruthy();

    const suppression = providerItem(container, "suppression");
    expect(within(suppression).getByText("Stale")).toBeTruthy();
    expect(within(suppression).queryByText("Suppressed")).toBeNull();
  });
});
