// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { stubApiFetch } from "@/test-utils/api-fetch";

const session = vi.hoisted(() => ({ superuser: false }));

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({ user: { is_superuser: session.superuser } }),
}));
vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({ notifications: true }),
}));

import { NotificationPreferencesCard } from "./notification-preferences";

const GET = "GET /api/v1/notifications/preferences";
const PUT = "PUT /api/v1/notifications/preferences";

let muted: string[];
let api: ReturnType<typeof stubApiFetch>;

function renderCard() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <NotificationPreferencesCard />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  muted = ["library"];
  api = stubApiFetch({
    [GET]: () => ({ body: { muted } }),
    [PUT]: (call) => {
      muted = (call.body as { muted: string[] }).muted;
      return { body: { muted } };
    },
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps the other muted categories when one changes", async () => {
  session.superuser = true;
  renderCard();
  const requests = await screen.findByRole("switch", { name: "Requests" });
  await waitFor(() => expect(requests.getAttribute("aria-disabled")).not.toBe("true"));
  act(() => {
    fireEvent.click(requests);
  });
  await waitFor(() => expect(api.callsTo(PUT)).toHaveLength(1));
  expect(muted).toEqual(["library", "requests"]);
});

it("shows only the category that a user without the administrator role can get", async () => {
  session.superuser = false;
  renderCard();
  expect(await screen.findByRole("switch", { name: "Requests" })).toBeTruthy();
  expect(screen.getAllByRole("switch")).toHaveLength(1);
});
