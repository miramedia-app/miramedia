// @vitest-environment jsdom
import type * as React from "react";
import { afterEach, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ConfirmHost } from "@/components/confirm-dialog";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";
import { SessionsCard } from "./sessions";
import { TwoFactorCard } from "./two-factor";

const FACTOR = "/api/v1/users/me/second-factor";
const SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ";

function show(card: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      {card}
      <ConfirmHost />
    </QueryClientProvider>,
  );
}

function stubFactor(enabled: boolean, extra: Record<string, (call: never) => ApiReply> = {}) {
  const state = { enabled };
  const api = stubApiFetch({
    "GET /api/v1/auth/metadata": () => ({ body: { password_login: true } }),
    [`GET ${FACTOR}`]: () => ({
      body: { enabled: state.enabled, confirmed_at: null, recovery_codes_left: 8 },
    }),
    [`POST ${FACTOR}`]: () => ({
      body: { secret: SECRET, uri: `otpauth://totp/MiraMedia:a?secret=${SECRET}` },
    }),
    [`POST ${FACTOR}/confirm`]: () => {
      state.enabled = true;
      return { body: { recovery_codes: ["aaaa-bbbb-cccc"] } };
    },
    [`POST ${FACTOR}/disable`]: () => {
      state.enabled = false;
      return { status: 204 };
    },
    ...extra,
  });
  return api;
}

const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const press = async (name: string) => fireEvent.click(await screen.findByRole("button", { name }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows the QR code, the key, and then the recovery codes", async () => {
  const api = stubFactor(false);
  show(<TwoFactorCard />);
  await press("Set up");
  type("Current password", "secret");
  await press("Continue");
  expect(await screen.findByRole("img", { name: /QR code/ })).toBeTruthy();
  expect(screen.getByText("GEZD GNBV GY3T QOJQ GEZD GNBV GY3T QOJQ")).toBeTruthy();
  type("Code from the app", "123456");
  await press("Turn on");
  expect(await screen.findByText("aaaa-bbbb-cccc")).toBeTruthy();
  expect(api.callsTo(`POST ${FACTOR}/confirm`)[0].body).toEqual({ code: "123456" });
  await press("I saved the codes");
  expect(await screen.findByText("Recovery codes left: 8")).toBeTruthy();
  expect(screen.queryByText("aaaa-bbbb-cccc")).toBeNull();
});

it("needs the password and a code to turn it off", async () => {
  const api = stubFactor(true);
  show(<TwoFactorCard />);
  await press("Turn off");
  type("Current password", "secret");
  const submit = screen.getByRole<HTMLButtonElement>("button", { name: "Turn off" });
  expect(submit.disabled).toBe(true);
  type("Code from the app, or a recovery code", "123456");
  await press("Turn off");
  expect(await screen.findByRole("button", { name: "Set up" })).toBeTruthy();
  expect(api.callsTo(`POST ${FACTOR}/disable`)[0].body).toEqual({
    current_password: "secret",
    code: "123456",
  });
});

it("does not offer the setup when only the account provider can log in", async () => {
  const api = stubFactor(false, {
    "GET /api/v1/auth/metadata": () => ({ body: { password_login: false } }),
  });
  show(<TwoFactorCard />);
  await waitFor(() => expect(api.callsTo("GET /api/v1/auth/metadata")).toHaveLength(1));
  await waitFor(() => expect(screen.queryByText("Two-factor authentication")).toBeNull());
});

it("ends another session, but offers no button for this one", async () => {
  const time = "2026-01-01T10:00:00Z";
  const row = { created_at: time, last_used_at: time, expires_at: time };
  let rows = [
    { ...row, id: "1", user_agent: "Firefox/1 Linux", current: true },
    { ...row, id: "2", user_agent: null, current: false },
  ];
  const api = stubApiFetch({
    "GET /api/v1/users/me/sessions": () => ({ body: rows }),
    "DELETE /api/v1/users/me/sessions/2": () => {
      rows = rows.slice(0, 1);
      return { status: 204 };
    },
  });
  show(<SessionsCard />);
  await press("Log out Unknown device");
  await waitFor(() => expect(screen.queryByText("Unknown device")).toBeNull());
  expect(api.callsTo("DELETE /api/v1/users/me/sessions/2")).toHaveLength(1);
  expect(screen.getByText("This session")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^Log out Firefox/ })).toBeNull();
  const all = screen.getByRole<HTMLButtonElement>("button", { name: "Log out all others" });
  expect(all.disabled).toBe(true);
});
