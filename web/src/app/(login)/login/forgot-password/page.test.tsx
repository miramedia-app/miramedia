// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast, Toaster } from "sonner";

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const api = vi.hoisted(() => ({ post: vi.fn() }));

/** Map a scripted outcome onto the network reply the real client sees. */
function toReply(result: ResetResponse): ApiReply {
  if (result.error !== undefined) return { status: 400, body: result.error };
  return { status: 200, body: result.data ?? {} };
}

import ForgotPasswordPage from "./page";

const EMAIL = "reset-user@example.test";
const FAILURE = "Failed to send reset email";
const RECEIVED = "Password reset request received.";
const TRANSPORT_FAILURE = "Failed to fetch";
const API_FAILURE = "rejected";

type ResetResponse = { data?: unknown; error?: { detail: string } };

const escapedErrors: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  escapedErrors.push(reason);
}

function onWindowError(event: Event) {
  const errorEvent = event as ErrorEvent;
  escapedErrors.push(errorEvent.error ?? errorEvent.message);
  event.preventDefault();
}

function renderPage() {
  return render(
    <>
      <ForgotPasswordPage />
      <Toaster />
    </>,
  );
}

function emailField() {
  return screen.getByLabelText("Email") as HTMLInputElement;
}

function submitButton() {
  return screen.getByRole("button", { name: /Send(ing)? Reset Email/ }) as HTMLButtonElement;
}

function fillEmail() {
  fireEvent.change(emailField(), { target: { value: EMAIL } });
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

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

async function expectRecoveredAfterFailure(detail: string) {
  await waitFor(() => {
    expect(screen.getByText(FAILURE)).toBeTruthy();
    expect(emailField().disabled).toBe(false);
    expect(submitButton().disabled).toBe(false);
  });
  expect(emailField().value).toBe(EMAIL);
  expect(screen.queryByText(RECEIVED)).toBeNull();
  expect(screen.queryByText(detail)).toBeNull();
}

async function expectRetrySucceeds() {
  fireEvent.click(submitButton());

  await waitFor(() => {
    expect(screen.getByText(RECEIVED)).toBeTruthy();
  });
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(api.post).toHaveBeenLastCalledWith("/api/v1/auth/forgot-password", {
    body: { email: EMAIL },
  });
}

beforeEach(() => {
  escapedErrors.length = 0;
  api.post.mockReset();
  stubApiFetch({
    "POST /api/v1/auth/forgot-password": async (call) =>
      toReply(await api.post("/api/v1/auth/forgot-password", { body: call.body })),
  });
  vi.spyOn(console, "error").mockImplementation(() => {});
  process.on("unhandledRejection", onUnhandledRejection);
  window.addEventListener("error", onWindowError);
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  toast.dismiss();
  cleanup();
  process.off("unhandledRejection", onUnhandledRejection);
  window.removeEventListener("error", onWindowError);
  expect(escapedErrors).toEqual([]);
});

describe("ForgotPasswordPage", () => {
  it("keeps the address and re-enables the form when the request is rejected, then succeeds on a manual retry", async () => {
    const pending = deferred<ResetResponse>();
    api.post.mockReturnValueOnce(pending.promise);
    api.post.mockResolvedValueOnce({ data: {}, error: undefined });

    renderPage();
    fillEmail();
    fireEvent.click(submitButton());

    await waitFor(() => {
      expect(emailField().disabled).toBe(true);
    });

    pending.reject(new TypeError(TRANSPORT_FAILURE));

    await expectRecoveredAfterFailure(TRANSPORT_FAILURE);
    expect(api.post).toHaveBeenCalledTimes(1);

    await settle();
    expect(escapedErrors).toEqual([]);

    await expectRetrySucceeds();
  });

  it("keeps the address when the request returns an error, then succeeds on a manual retry", async () => {
    api.post.mockResolvedValueOnce({ data: undefined, error: { detail: API_FAILURE } });
    api.post.mockResolvedValueOnce({ data: {}, error: undefined });

    renderPage();
    fillEmail();
    fireEvent.click(submitButton());

    await expectRecoveredAfterFailure(API_FAILURE);
    expect(api.post).toHaveBeenCalledTimes(1);

    await expectRetrySucceeds();
  });

  it("locks the form while the request is pending, then lets the user start over after success", async () => {
    const pending = deferred<ResetResponse>();
    api.post.mockReturnValueOnce(pending.promise);

    renderPage();
    fillEmail();
    const form = submitButton().closest("form") as HTMLFormElement;
    fireEvent.submit(form);

    await waitFor(() => {
      expect(emailField().disabled).toBe(true);
      expect(submitButton().disabled).toBe(true);
    });
    expect(emailField().value).toBe(EMAIL);

    fireEvent.submit(form);
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(RECEIVED)).toBeNull();

    pending.resolve({ data: {}, error: undefined });

    await waitFor(() => {
      expect(screen.getByText(RECEIVED)).toBeTruthy();
    });
    expect(screen.queryByText(FAILURE)).toBeNull();
    expect(api.post).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "try again" }));

    expect(screen.queryByText(RECEIVED)).toBeNull();
    expect(emailField().value).toBe("");
    expect(emailField().disabled).toBe(false);
  });
});
