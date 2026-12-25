// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { stubApiFetch } from "@/test-utils/api-fetch";

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({ trakt: true }),
}));

import { TraktAccountCard } from "./trakt-account";

const CODE = {
  device_code: "device",
  user_code: "AB12CD34",
  verification_url: "https://trakt.tv/activate",
  expires_in: 600,
  interval: 0,
};
const none = { status: "none", connected_at: null };

function renderCard(status: string, check: () => { status?: number; body: unknown }) {
  const api = stubApiFetch({
    "GET /api/v1/users/me/trakt": () => ({ body: { ...none, status } }),
    "POST /api/v1/users/me/trakt/code": () => ({ body: CODE }),
    "POST /api/v1/users/me/trakt/check": check,
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <TraktAccountCard />
    </QueryClientProvider>,
  );
  return api;
}

async function connect() {
  const button = await screen.findByRole("button", { name: "Connect" });
  act(() => {
    fireEvent.click(button);
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("asks until the user entered the code", async () => {
  let checks = 0;
  const api = renderCard("lost", () => {
    checks += 1;
    return { body: checks < 3 ? none : { status: "connected", connected_at: "2026-01-01" } };
  });
  expect((await screen.findByRole("alert")).textContent).toContain("Connect your account again");
  await connect();
  expect(await screen.findByText("AB12CD34")).toBeTruthy();
  expect(await screen.findByText("Your account is connected.")).toBeTruthy();
  const calls = api.callsTo("POST /api/v1/users/me/trakt/check");
  expect(calls).toHaveLength(3);
  expect(calls[0]?.body).toEqual({ device_code: "device" });
});

it("stops when Trakt refuses the code", async () => {
  const api = renderCard("none", () => ({ status: 400, body: { detail: "Start again." } }));
  await screen.findByText("No account is connected.");
  await connect();
  expect((await screen.findByRole("alert")).textContent).toBe("Start again.");
  expect(api.callsTo("POST /api/v1/users/me/trakt/check")).toHaveLength(1);
});
