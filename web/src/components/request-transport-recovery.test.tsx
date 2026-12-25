// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast, Toaster } from "sonner";
import type { MediaRequest, PublicMovie } from "@/lib/api/gen/models";
import { stubApiFetch } from "@/test-utils/api-fetch";

const session = vi.hoisted(() => ({
  isSuperuser: false,
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/requests",
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    prefetch: vi.fn(),
  }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: {
    href: string;
    children: React.ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({
    user: { id: "user-1", is_superuser: session.isSuperuser },
    isLoading: false,
    refresh: () => undefined,
  }),
}));

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({
    requests: true,
    subtitles: false,
    ready: true,
  }),
}));

vi.mock("@/hooks/use-mobile", () => ({
  useIsMobile: () => false,
}));

vi.mock("@/components/dashboard-header", () => ({
  DashboardHeader: () => <div>Requests</div>,
}));

import { MediaActionsMenu } from "./media-actions-menu";
import { RequestMediaDialog } from "./request-media-dialog";
import RequestsPage from "@/app/(dashboard)/dashboard/requests/page";

const movie = {
  id: "movie-1",
  name: "Dune",
  year: 2021,
  external_id: "438631",
  metadata_provider: "tmdb",
} as PublicMovie;

const transportFailure = () => {
  throw new TypeError("Failed to fetch");
};

function listReply(rows: MediaRequest[]) {
  return {
    body: rows.map((item) => ({ ...item })),
    headers: { "x-total-count": String(rows.length) },
  };
}

function pendingRequest(id: string, title: string): MediaRequest {
  return {
    id,
    media_type: "movie",
    title,
    external_id: "tt1",
    imdb_id: null,
    metadata_provider: "tmdb",
    movie_id: null,
    show_id: null,
    season_numbers: [],
    status: "pending",
    wanted_quality: null,
    requested_by_id: null,
    requested_by_username: null,
    decided_by_id: null,
    note: null,
    source: "native",
    tmdb_id: null,
    seerr_request_id: null,
    seerr_media_id: null,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      {ui}
      <Toaster />
    </QueryClientProvider>,
  );
}

function noteField() {
  return screen.getByPlaceholderText("Any additional details...") as HTMLTextAreaElement;
}

function submitButton() {
  return screen.getByRole("button", { name: "Submit Request" }) as HTMLButtonElement;
}

function isDisabled(button: HTMLButtonElement) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

const QUALITY_VALUES: Record<string, string> = {
  Default: "default",
  "4K": "1",
  "1080p": "2",
  "720p": "3",
  SD: "4",
};

function qualityInput() {
  const trigger = screen.getByRole("combobox");
  const input = document.getElementById(`${trigger.id}-hidden-input`);
  if (!(input instanceof HTMLInputElement)) {
    throw new Error("Preferred quality input is missing");
  }
  return input;
}

async function chooseQuality(label: string) {
  const trigger = screen.getByRole("combobox");
  fireEvent.mouseDown(trigger);
  const option = await screen.findByRole("option", { name: label });
  fireEvent.pointerDown(option, { pointerType: "mouse", button: 0 });
  fireEvent.click(option);
  await waitFor(() => {
    expect(qualityInput().value).toBe(QUALITY_VALUES[label]);
  });
}

async function fillRequest(note: string, quality: string) {
  fireEvent.change(noteField(), { target: { value: note } });
  await chooseQuality(quality);
}

beforeEach(() => {
  session.isSuperuser = false;
  localStorage.clear();
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.unstubAllGlobals();
});

describe("request transport recovery", () => {
  it("keeps the media request form usable after a transport failure, then resets it on retry", async () => {
    const postRequest = pendingRequest("req-1", "Dune");
    const api = stubApiFetch({
      "POST /api/v1/requests": transportFailure,
    });

    renderWithQuery(<MediaActionsMenu media={movie} mediaType="movie" />);
    fireEvent.click(screen.getByRole("button", { name: "Request" }));
    await fillRequest("Need the 1080p cut", "1080p");
    fireEvent.click(submitButton());

    await waitFor(() => {
      expect(screen.getByText("Failed to submit request")).toBeTruthy();
      expect(isDisabled(submitButton())).toBe(false);
    });
    expect(noteField().value).toBe("Need the 1080p cut");
    expect(qualityInput().value).toBe("2");
    expect(screen.getByText("Request Movie")).toBeTruthy();

    api.routes["POST /api/v1/requests"] = () => ({ status: 201, body: postRequest });
    fireEvent.click(submitButton());
    await waitFor(() => {
      expect(screen.getByText('Request for "Dune (2021)" submitted')).toBeTruthy();
    });
    expect(screen.queryByRole("button", { name: "Submit Request" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Request" }));
    expect(noteField().value).toBe("");
    expect(qualityInput().value).toBe("default");
  });

  it("keeps the request dialog usable after a transport failure, then resets it on retry", async () => {
    const postRequest = { ...pendingRequest("req-2", "Andor"), media_type: "show" as const };
    const api = stubApiFetch({
      "POST /api/v1/requests": transportFailure,
    });

    renderWithQuery(
      <RequestMediaDialog
        mediaType="show"
        title="Andor"
        externalId="83867"
        metadataProvider="tmdb"
        showId="show-1"
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Request" }));
    fireEvent.change(screen.getByLabelText("Seasons (optional)"), { target: { value: "2" } });
    await fillRequest("Season two only", "4K");
    fireEvent.click(submitButton());

    await waitFor(() => {
      expect(screen.getByText("Failed to submit request")).toBeTruthy();
      expect(isDisabled(submitButton())).toBe(false);
    });
    expect(noteField().value).toBe("Season two only");
    expect(qualityInput().value).toBe("1");
    expect(screen.getByText("Request Show")).toBeTruthy();

    api.routes["POST /api/v1/requests"] = () => ({ status: 201, body: postRequest });
    fireEvent.click(submitButton());
    await waitFor(() => {
      expect(screen.getByText('Request for "Andor" submitted')).toBeTruthy();
    });
    expect(api.callsTo("POST /api/v1/requests").at(-1)?.body).toMatchObject({
      season_numbers: [2],
      show_id: "show-1",
    });
    expect(screen.queryByRole("button", { name: "Submit Request" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Request" }));
    expect(noteField().value).toBe("");
    expect(qualityInput().value).toBe("default");
  });

  it("keeps a pending request after approve fails, then shows the approved state on retry", async () => {
    session.isSuperuser = true;
    const rows = [pendingRequest("req-approve", "Arrival")];
    const api = stubApiFetch({
      "GET /api/v1/requests": () => listReply(rows),
      "PATCH /api/v1/requests/req-approve/approve": transportFailure,
    });

    renderWithQuery(<RequestsPage />);
    const row = await screen.findByRole("row", { name: /Arrival/ });
    fireEvent.click(within(row).getByRole("button", { name: "Approve" }));

    await waitFor(() => {
      expect(screen.getByText("Failed to approve request")).toBeTruthy();
    });
    expect(within(screen.getByRole("row", { name: /Arrival/ })).getByText("Pending")).toBeTruthy();

    expect(api.callsTo("PATCH /api/v1/requests/req-approve/approve")).toHaveLength(1);
    api.routes["PATCH /api/v1/requests/req-approve/approve"] = () => {
      rows[0] = { ...rows[0], status: "approved" };
      return { body: rows[0] };
    };
    fireEvent.click(
      within(screen.getByRole("row", { name: /Arrival/ })).getByRole("button", { name: "Approve" }),
    );
    await waitFor(() => {
      expect(screen.getByText("Request approved")).toBeTruthy();
      expect(
        within(screen.getByRole("row", { name: /Arrival/ })).getByText("Approved"),
      ).toBeTruthy();
    });
  });

  it("keeps a pending request after reject fails, then shows the rejected state on retry", async () => {
    session.isSuperuser = true;
    const rows = [pendingRequest("req-reject", "Blade Runner")];
    const api = stubApiFetch({
      "GET /api/v1/requests": () => listReply(rows),
      "PATCH /api/v1/requests/req-reject/reject": transportFailure,
    });

    renderWithQuery(<RequestsPage />);
    const row = await screen.findByRole("row", { name: /Blade Runner/ });
    fireEvent.click(within(row).getByRole("button", { name: "Reject" }));

    await waitFor(() => {
      expect(screen.getByText("Failed to reject request")).toBeTruthy();
    });
    expect(
      within(screen.getByRole("row", { name: /Blade Runner/ })).getByText("Pending"),
    ).toBeTruthy();

    expect(api.callsTo("PATCH /api/v1/requests/req-reject/reject")).toHaveLength(1);
    api.routes["PATCH /api/v1/requests/req-reject/reject"] = () => {
      rows[0] = { ...rows[0], status: "rejected" };
      return { body: rows[0] };
    };
    fireEvent.click(
      within(screen.getByRole("row", { name: /Blade Runner/ })).getByRole("button", {
        name: "Reject",
      }),
    );
    await waitFor(() => {
      expect(screen.getByText("Request rejected")).toBeTruthy();
      expect(
        within(screen.getByRole("row", { name: /Blade Runner/ })).getByText("Rejected"),
      ).toBeTruthy();
    });
  });

  it("keeps a request after delete fails, then removes it on retry", async () => {
    session.isSuperuser = true;
    const rows = [pendingRequest("req-delete", "Contact")];
    const api = stubApiFetch({
      "GET /api/v1/requests": () => listReply(rows),
      "DELETE /api/v1/requests/req-delete": transportFailure,
    });

    renderWithQuery(<RequestsPage />);
    const row = await screen.findByRole("row", { name: /Contact/ });
    fireEvent.mouseDown(within(row).getByRole("button", { name: "Actions for Contact" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));

    await waitFor(() => {
      expect(screen.getByText("Failed to delete request")).toBeTruthy();
    });
    expect(screen.getByRole("row", { name: /Contact/ })).toBeTruthy();

    expect(api.callsTo("DELETE /api/v1/requests/req-delete")).toHaveLength(1);
    api.routes["DELETE /api/v1/requests/req-delete"] = () => {
      rows.splice(0, rows.length);
      return { status: 204 };
    };
    fireEvent.mouseDown(
      within(screen.getByRole("row", { name: /Contact/ })).getByRole("button", {
        name: "Actions for Contact",
      }),
    );
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    await waitFor(() => {
      expect(screen.getByText("Request deleted")).toBeTruthy();
      expect(screen.queryByRole("row", { name: /Contact/ })).toBeNull();
    });
    expect(screen.getByText("No requests yet")).toBeTruthy();
  });

  it("shows the reason of a refused request and does not send wrong seasons", async () => {
    const api = stubApiFetch({
      "POST /api/v1/requests": () => ({
        status: 409,
        body: { detail: "You already have an open request for Andor." },
      }),
    });

    renderWithQuery(<RequestMediaDialog mediaType="show" title="Andor" externalId="83867" />);
    fireEvent.click(screen.getByRole("button", { name: "Request" }));
    const seasons = screen.getByLabelText("Seasons (optional)");
    fireEvent.change(seasons, { target: { value: "two" } });
    expect(isDisabled(submitButton())).toBe(true);
    fireEvent.change(seasons, { target: { value: "" } });
    fireEvent.click(submitButton());

    expect(await screen.findByText("You already have an open request for Andor.")).toBeTruthy();
    expect(api.callsTo("POST /api/v1/requests")).toHaveLength(1);
  });

  it("lets a regular user edit and delete an own request, but not decide", async () => {
    const rows = [{ ...pendingRequest("req-own", "Metropolis"), note: "Long cut" }];
    const api = stubApiFetch({
      "GET /api/v1/requests": () => listReply(rows),
      "PUT /api/v1/requests/req-own": () => ({ body: rows[0] }),
      "DELETE /api/v1/requests/req-own": () => ({ status: 204 }),
    });

    renderWithQuery(<RequestsPage />);
    const row = await screen.findByRole("row", { name: /Metropolis/ });
    expect(within(row).queryByRole("button", { name: "Approve" })).toBeNull();
    const menu = () => within(row).getByRole("button", { name: "Actions for Metropolis" });

    fireEvent.mouseDown(menu());
    fireEvent.click(await screen.findByRole("menuitem", { name: "Edit" }));
    expect(noteField().value).toBe("Long cut");
    fireEvent.change(noteField(), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Request saved")).toBeTruthy();
    expect(api.callsTo("PUT /api/v1/requests/req-own")[0]?.body).toEqual({
      wanted_quality: null,
      note: null,
    });

    fireEvent.mouseDown(menu());
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    expect(await screen.findByText("Request deleted")).toBeTruthy();
  });
});
