// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { ConfirmHost } from "@/components/confirm-dialog";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { CalendarLinks } from "./calendar-links";

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const LINKS = "/api/v1/users/me/calendar-feed-tokens";
const phone = {
  id: "a",
  name: "Phone",
  preview: "K9d2",
  created_at: "2026-10-01T00:00:00Z",
  last_used_at: null,
  expires_at: null,
};

function open(rows: object[]) {
  const api = stubApiFetch({ [`GET ${LINKS}`]: () => ({ body: rows }) });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CalendarLinks />
      <ConfirmHost />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Calendar link" }));
  return api;
}

it("shows the full address one time", async () => {
  const api = open([]);
  api.routes[`POST ${LINKS}`] = () => ({
    status: 201,
    body: { ...phone, feed_path: "/media/api/v1/calendar/feed/mmcal_secret.ics" },
  });
  fireEvent.change(await screen.findByLabelText("Name"), { target: { value: " Phone " } });
  fireEvent.click(screen.getByRole("button", { name: "New link" }));

  const field = await screen.findByLabelText<HTMLInputElement>("Link address");
  expect(field.value).toBe(`${window.location.origin}/media/api/v1/calendar/feed/mmcal_secret.ics`);
  expect(api.callsTo(`POST ${LINKS}`)[0].body).toEqual({ name: "Phone", expires_at: null });

  fireEvent.keyDown(field, { key: "Escape" });
  await waitFor(() => expect(screen.queryByLabelText("Link address")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "Calendar link" }));
  await screen.findByText("Your links");
  expect(document.body.innerHTML).not.toContain("mmcal_secret");
});

it("asks before it replaces a link", async () => {
  const api = open([phone]);
  api.routes[`POST ${LINKS}/a/rotate`] = () => ({
    body: { ...phone, feed_path: "/api/v1/calendar/feed/mmcal_new.ics" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Make a new link for Phone" }));
  expect(api.callsTo(`POST ${LINKS}/a/rotate`)).toHaveLength(0);
  fireEvent.click(await screen.findByRole("button", { name: "Make new link" }));
  expect((await screen.findByLabelText<HTMLInputElement>("Link address")).value).toContain(
    "mmcal_new",
  );
});
