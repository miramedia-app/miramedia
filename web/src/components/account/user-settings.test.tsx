// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast, Toaster } from "sonner";

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const api = vi.hoisted(() => ({
  patch: vi.fn(),
}));

type Outcome = { data?: unknown; error?: unknown };

/** Map a scripted outcome onto the network reply the real client sees. */
function toReply(result: Outcome): ApiReply {
  if (result.error !== undefined) return { status: 400, body: result.error };
  return { status: 200, body: result.data ?? {} };
}

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({
    user: {
      id: "user-1",
      email: "ada@example.com",
      username: "ada",
      is_active: true,
      is_superuser: false,
      is_verified: true,
    },
    isLoading: false,
    refresh: () => undefined,
  }),
}));

import { UserSettings } from "@/components/account/user-settings";

const SUCCESS = "Account updated successfully.";
const FAILURE = "Failed to update account";
const EMAIL = "new@example.com";
const PASSWORD = "correct-horse";
const CURRENT_PASSWORD = "old-battery";
const OTHER_PASSWORD = "other-horse";
const TRANSPORT_FAILURE = "Failed to fetch";
const API_FAILURE = "rejected";
const REFRESH_FAILURE = "refresh failed";

const escapedErrors: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  escapedErrors.push(reason);
}

function onWindowError(event: Event) {
  const errorEvent = event as ErrorEvent;
  escapedErrors.push(errorEvent.error ?? errorEvent.message);
  event.preventDefault();
}

function renderWithQuery(ui: React.ReactNode) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={qc}>
      {ui}
      <Toaster />
    </QueryClientProvider>,
  );
  return { qc, ...view };
}

function saveButton() {
  return screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
}

function inputByPlaceholder(placeholder: string) {
  return screen.getByPlaceholderText(placeholder) as HTMLInputElement;
}

function emailField() {
  return inputByPlaceholder("Leave empty to keep current email");
}

function passwordField() {
  return inputByPlaceholder("Enter new password");
}

function confirmField() {
  return inputByPlaceholder("Confirm new password");
}

function currentPasswordField() {
  return inputByPlaceholder("Enter current password");
}

function fill(element: HTMLInputElement, value: string) {
  fireEvent.change(element, { target: { value } });
}

function isDisabled(control: HTMLButtonElement | HTMLInputElement) {
  return control.disabled || control.getAttribute("aria-disabled") === "true";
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

function fillDraft() {
  fill(emailField(), EMAIL);
  fill(passwordField(), PASSWORD);
  fill(confirmField(), PASSWORD);
}

function expectDraft() {
  expect(emailField().value).toBe(EMAIL);
  expect(passwordField().value).toBe(PASSWORD);
  expect(confirmField().value).toBe(PASSWORD);
}

function expectCleared() {
  expect(emailField().value).toBe("");
  expect(passwordField().value).toBe("");
  expect(confirmField().value).toBe("");
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

beforeEach(() => {
  escapedErrors.length = 0;
  api.patch.mockReset();
  api.patch.mockResolvedValue({ data: {}, error: undefined });
  stubApiFetch({
    "PATCH /api/v1/users/me": async (call) =>
      toReply(await api.patch("/api/v1/users/me", { body: call.body })),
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

describe("UserSettings", () => {
  it("keeps Save blocked when the form is blank", () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);

    expect(screen.getByDisplayValue("ada@example.com")).toBeTruthy();
    expect(isDisabled(saveButton())).toBe(true);

    fireEvent.click(saveButton());

    expect(api.patch).not.toHaveBeenCalled();
  });

  it("saves an email change when the password is empty", async () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(emailField(), EMAIL);

    expect(isDisabled(saveButton())).toBe(false);
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(emailField().value).toBe("");
    });
    expect(passwordField().value).toBe("");
    expect(confirmField().value).toBe("");
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, email: EMAIL },
    });
  });

  it("keeps Save blocked without the current password", () => {
    renderWithQuery(<UserSettings />);
    fill(emailField(), EMAIL);

    expect(isDisabled(saveButton())).toBe(true);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    expect(isDisabled(saveButton())).toBe(false);
  });

  it("tells the user when the current password is wrong and keeps the draft", async () => {
    api.patch.mockResolvedValue({
      data: undefined,
      error: { detail: "UPDATE_USER_INVALID_CURRENT_PASSWORD" },
    });
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), "wrong");
    fill(emailField(), EMAIL);
    fireEvent.click(saveButton());

    expect(await screen.findByText("The current password is not correct.")).toBeTruthy();
    expect(emailField().value).toBe(EMAIL);
  });

  it("saves a password when the confirmation is the same", async () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(passwordField(), PASSWORD);
    fill(confirmField(), PASSWORD);

    expect(isDisabled(saveButton())).toBe(false);
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(passwordField().value).toBe("");
      expect(confirmField().value).toBe("");
    });
    expect(emailField().value).toBe("");
    expect(api.patch).toHaveBeenCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, password: PASSWORD },
    });
  });

  it("keeps Save blocked when the password confirmation does not match", () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(passwordField(), PASSWORD);
    fill(confirmField(), OTHER_PASSWORD);

    expect(isDisabled(saveButton())).toBe(true);
    fireEvent.click(saveButton());

    expect(api.patch).not.toHaveBeenCalled();
    expect(passwordField().value).toBe(PASSWORD);
    expect(confirmField().value).toBe(OTHER_PASSWORD);
  });

  it("keeps Save blocked when the password confirmation is blank", () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(passwordField(), PASSWORD);

    expect(isDisabled(saveButton())).toBe(true);
    fireEvent.click(saveButton());

    expect(api.patch).not.toHaveBeenCalled();
    expect(passwordField().value).toBe(PASSWORD);
    expect(confirmField().value).toBe("");
  });

  it("does not save an email change when the password confirmation does not match", () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(emailField(), EMAIL);
    fill(passwordField(), PASSWORD);
    fill(confirmField(), OTHER_PASSWORD);

    expect(isDisabled(saveButton())).toBe(true);
    fireEvent.click(saveButton());

    expect(api.patch).not.toHaveBeenCalled();
    expect(emailField().value).toBe(EMAIL);
    expect(passwordField().value).toBe(PASSWORD);
  });

  it("does not save an email change when the password confirmation is blank", () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(emailField(), EMAIL);
    fill(passwordField(), PASSWORD);

    expect(isDisabled(saveButton())).toBe(true);
    fireEvent.click(saveButton());

    expect(api.patch).not.toHaveBeenCalled();
    expect(emailField().value).toBe(EMAIL);
    expect(passwordField().value).toBe(PASSWORD);
    expect(confirmField().value).toBe("");
  });

  it("saves after the password confirmation is corrected and clears the inputs", async () => {
    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(emailField(), EMAIL);
    fill(passwordField(), PASSWORD);
    fill(confirmField(), OTHER_PASSWORD);

    expect(isDisabled(saveButton())).toBe(true);
    fireEvent.click(saveButton());
    expect(api.patch).not.toHaveBeenCalled();

    fill(confirmField(), PASSWORD);

    expect(isDisabled(saveButton())).toBe(false);
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(emailField().value).toBe("");
      expect(passwordField().value).toBe("");
      expect(confirmField().value).toBe("");
    });
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, password: PASSWORD, email: EMAIL },
    });
  });

  it("keeps Save blocked while the account request is pending", async () => {
    const pending = deferred<{ data: Record<string, never>; error?: undefined }>();
    api.patch.mockReturnValue(pending.promise);

    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fill(emailField(), EMAIL);
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(isDisabled(saveButton())).toBe(true);
    });
    expect(api.patch).toHaveBeenCalledTimes(1);

    fireEvent.click(saveButton());
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(emailField().value).toBe(EMAIL);

    pending.resolve({ data: {}, error: undefined });

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(emailField().value).toBe("");
    });
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, email: EMAIL },
    });
  });

  it("disables the draft inputs while the account save is pending, then clears them after success", async () => {
    const pending = deferred<{ data: Record<string, never>; error?: undefined }>();
    api.patch.mockReturnValueOnce(pending.promise);

    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fillDraft();
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(isDisabled(emailField())).toBe(true);
      expect(isDisabled(passwordField())).toBe(true);
      expect(isDisabled(confirmField())).toBe(true);
      expect(isDisabled(saveButton())).toBe(true);
    });
    expectDraft();
    expect(api.patch).toHaveBeenCalledTimes(1);

    fireEvent.click(saveButton());
    expect(api.patch).toHaveBeenCalledTimes(1);

    pending.resolve({ data: {}, error: undefined });

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expectCleared();
      expect(isDisabled(emailField())).toBe(false);
      expect(isDisabled(passwordField())).toBe(false);
      expect(isDisabled(confirmField())).toBe(false);
    });
    expect(screen.queryByText(FAILURE)).toBeNull();
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, password: PASSWORD, email: EMAIL },
    });
  });

  it("keeps the draft when the account request is rejected, then saves on a manual retry", async () => {
    const pending = deferred<{ data: Record<string, never>; error?: undefined }>();
    api.patch.mockReturnValueOnce(pending.promise);
    api.patch.mockResolvedValueOnce({ data: {}, error: undefined });

    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fillDraft();
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(isDisabled(emailField())).toBe(true);
    });
    expect(api.patch).toHaveBeenCalledTimes(1);

    pending.reject(new TypeError(TRANSPORT_FAILURE));

    await waitFor(() => {
      expect(screen.getByText(FAILURE)).toBeTruthy();
      expect(isDisabled(saveButton())).toBe(false);
      expect(isDisabled(emailField())).toBe(false);
    });
    expectDraft();
    expect(screen.queryByText(SUCCESS)).toBeNull();
    expect(screen.queryByText(PASSWORD)).toBeNull();
    expect(screen.queryByText(TRANSPORT_FAILURE)).toBeNull();
    expect(api.patch).toHaveBeenCalledTimes(1);

    await settle();
    expect(escapedErrors).toEqual([]);

    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expectCleared();
    });
    expect(api.patch).toHaveBeenCalledTimes(2);
    expect(api.patch).toHaveBeenLastCalledWith("/api/v1/users/me", {
      body: { current_password: CURRENT_PASSWORD, password: PASSWORD, email: EMAIL },
    });
  });

  it("keeps the draft when the account update returns an error, then saves on a manual retry", async () => {
    const pending = deferred<{ data?: undefined; error: { detail: string } }>();
    api.patch.mockReturnValueOnce(pending.promise);
    api.patch.mockResolvedValueOnce({ data: {}, error: undefined });

    renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    fillDraft();
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(isDisabled(passwordField())).toBe(true);
      expect(isDisabled(confirmField())).toBe(true);
    });

    pending.resolve({ data: undefined, error: { detail: API_FAILURE } });

    await waitFor(() => {
      expect(screen.getByText(FAILURE)).toBeTruthy();
      expect(isDisabled(saveButton())).toBe(false);
    });
    expectDraft();
    expect(screen.queryByText(SUCCESS)).toBeNull();
    expect(screen.queryByText(PASSWORD)).toBeNull();
    expect(screen.queryByText(API_FAILURE)).toBeNull();
    expect(api.patch).toHaveBeenCalledTimes(1);

    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expectCleared();
    });
    expect(api.patch).toHaveBeenCalledTimes(2);
  });

  it("keeps the success notice when the account cache refresh fails", async () => {
    const { qc } = renderWithQuery(<UserSettings />);
    fill(currentPasswordField(), CURRENT_PASSWORD);
    const refresh = vi.spyOn(qc, "invalidateQueries").mockImplementationOnce(() => {
      return Promise.reject(new Error(REFRESH_FAILURE));
    });

    fill(emailField(), EMAIL);
    fireEvent.click(saveButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(emailField().value).toBe("");
    });
    expect(refresh).toHaveBeenCalledWith({ queryKey: ["users", "me"] });
    expect(screen.queryByText(FAILURE)).toBeNull();
    expect(screen.queryByText(REFRESH_FAILURE)).toBeNull();
    expect(passwordField().value).toBe("");
    expect(confirmField().value).toBe("");
    expect(isDisabled(saveButton())).toBe(true);
    expect(api.patch).toHaveBeenCalledTimes(1);

    await settle();
    expect(escapedErrors).toEqual([]);
  });
});
