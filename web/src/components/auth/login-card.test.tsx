// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const navigate = vi.hoisted(() => vi.fn());
vi.mock("@/lib/auth", async (original) => ({
  ...(await original<typeof import("@/lib/auth")>()),
  beginAuthTransition: async () => {},
  hardNavigate: navigate,
}));

import { LoginCard } from "./login-card";

const LOGIN = "POST /api/v1/auth/cookie/login";
const code = () => screen.queryByLabelText<HTMLInputElement>("Code from your authenticator app");

function show(replies: ApiReply[]) {
  const api = stubApiFetch({ [LOGIN]: () => replies.shift() ?? { status: 204 } });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LoginCard oauthProviderNames={[]} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@example.com" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "secret" } });
  return api;
}
const submit = () => fireEvent.click(screen.getByRole("button", { name: "Login" }));

afterEach(() => {
  cleanup();
  navigate.mockReset();
  vi.unstubAllGlobals();
});

it("asks for the code only when the account needs it", async () => {
  const api = show([
    { status: 400, body: { detail: "LOGIN_SECOND_FACTOR_REQUIRED" } },
    { status: 400, body: { detail: "LOGIN_SECOND_FACTOR_INVALID" } },
    { status: 204 },
  ]);
  expect(code()).toBeNull();
  submit();
  await waitFor(() => expect(code()).toBeTruthy());
  expect(screen.queryByRole("alert")).toBeNull();

  fireEvent.change(code()!, { target: { value: "000000" } });
  submit();
  expect((await screen.findByRole("alert")).textContent).toContain("The code is not correct");
  expect(code()!.value).toBe("");
  expect(navigate).not.toHaveBeenCalled();

  fireEvent.change(code()!, { target: { value: "123456" } });
  submit();
  await waitFor(() => expect(navigate).toHaveBeenCalled());
  // The client sends a form, which the stub does not read as JSON.
  const form = api.fetchMock.mock.lastCall?.[1]?.body;
  expect(new URLSearchParams(form as URLSearchParams).get("code")).toBe("123456");
});

it("shows the wait time after too many attempts", async () => {
  show([{ status: 429, body: { detail: "Too many requests. Try again in 40s." } }]);
  submit();
  expect((await screen.findByRole("alert")).textContent).toContain("Try again in 40s");
});
