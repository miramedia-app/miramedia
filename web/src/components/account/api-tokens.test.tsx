// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast, Toaster } from "sonner";
import type { ApiTokenRead } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const confirmAction = vi.hoisted(() => vi.fn(async () => true));
vi.mock("@/components/confirm-dialog", () => ({ confirmAction }));

const api = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  del: vi.fn(),
}));

type Outcome = { data?: unknown; error?: unknown; response?: { ok: boolean; status: number } };

/** Map a scripted outcome onto the network reply the real client sees. */
function toReply(result: Outcome): ApiReply {
  if (result.error !== undefined) return { status: 503, body: { detail: result.error } };
  if (result.response && !result.response.ok) return { status: result.response.status };
  if (result.data === undefined) return { status: 204 };
  return { status: 200, body: result.data };
}

import { ApiTokens } from "@/components/account/api-tokens";

const LIST_PATH = "/api/v1/users/me/tokens";
const DELETE_PATH = "/api/v1/users/me/tokens/11111111-1111-1111-1111-111111111111";
const TOKEN_NAME = "Home sensor";
const EXPIRES = "2026-12-01T09:30";
const SYNTHETIC_TOKEN = "mm_synthetic_once";
const EMPTY = "No API tokens yet.";
const LOAD_TITLE = "Could not load API tokens";
const LOAD_INITIAL = "The list request failed. Use Retry to load the list again.";
const LOAD_BACKGROUND =
  "The list could not be refreshed. Tokens from the last successful load stay on this page. Use Retry to load the list again.";
const CREATE_HTTP = "Failed to create token";
const CREATE_TRANSPORT =
  "The create request did not finish. Refresh the list and inspect it before you create another token. If a token was created, this page does not have its one-time value.";
const CREATE_REFRESH =
  "The token was created, but the list did not refresh. Use Retry to load the list again.";
const REVOKE_HTTP = "Failed to revoke token";
const REVOKE_TRANSPORT =
  "The revoke request did not finish. Refresh the list and check the token before you act on it.";
const PAST_TOAST_LIFETIME_MS = 5_000;

const unhandledRejections: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  unhandledRejections.push(reason);
}

function knownToken(): ApiTokenRead {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    name: TOKEN_NAME,
    preview: "wxyz",
    scopes: ["library:read"],
    created_at: "2026-01-01T00:00:00.000Z",
    last_used_at: null,
    expires_at: null,
  };
}

function listOk(tokens: ApiTokenRead[]) {
  return { data: tokens, error: undefined };
}

function listErr() {
  return { data: undefined, error: { detail: "unavailable" } };
}

function emptyHttpFailure() {
  return {
    data: undefined,
    error: undefined,
    response: { ok: false, status: 503 },
  };
}

function createdToken() {
  return {
    data: {
      id: "22222222-2222-2222-2222-222222222222",
      name: TOKEN_NAME,
      preview: "synt",
      scopes: ["library:read"],
      created_at: "2026-01-02T00:00:00.000Z",
      last_used_at: null,
      expires_at: null,
      token: SYNTHETIC_TOKEN,
    },
    error: undefined,
  };
}

function renderTokens() {
  const qc = new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
    },
  });
  const view = render(
    <QueryClientProvider client={qc}>
      <ApiTokens />
      <Toaster />
    </QueryClientProvider>,
  );
  return { qc, ...view };
}

function nameField() {
  return screen.getByLabelText("Name") as HTMLInputElement;
}

function expiresField() {
  return screen.getByLabelText("Expires (optional)") as HTMLInputElement;
}

function scopeBox() {
  return screen.getByRole("checkbox", { name: /library:read/ });
}

function createButton() {
  return screen.getByRole("button", { name: "Create" }) as HTMLButtonElement;
}

function revokeButton() {
  return screen.getByRole("button", { name: "Revoke token" }) as HTMLButtonElement;
}

function isDisabled(button: HTMLButtonElement) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

function postCount() {
  return api.post.mock.calls.filter(([path]) => path === LIST_PATH).length;
}

function deleteCount() {
  return api.del.mock.calls.filter(([path]) => path === DELETE_PATH).length;
}

function expectText(text: string) {
  expect(screen.getAllByText(text).length).toBeGreaterThan(0);
}

function createDialog() {
  return screen.getByRole("dialog", { name: /Create API Token/ });
}

function tokenRow() {
  const row = screen.getByText(TOKEN_NAME).closest("li");
  if (!(row instanceof HTMLElement)) throw new Error("Token row is missing");
  return row;
}

function expectCreateFailure(text: string) {
  expect(within(createDialog()).getByText(text)).toBeTruthy();
}

function expectRevokeFailure(text: string) {
  expect(within(tokenRow()).getByText(text)).toBeTruthy();
}

async function advancePastToastLifetime() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(PAST_TOAST_LIFETIME_MS);
  });
}

async function openCreateDialog() {
  fireEvent.click(screen.getByRole("button", { name: "Add Token" }));
  expect(await screen.findByText("Create API Token")).toBeTruthy();
}

function fillCreateForm() {
  fireEvent.change(nameField(), { target: { value: TOKEN_NAME } });
  fireEvent.click(scopeBox());
  fireEvent.change(expiresField(), { target: { value: EXPIRES } });
}

function expectCreateFormIntact() {
  expect(screen.getByText("Create API Token")).toBeTruthy();
  expect(nameField().value).toBe(TOKEN_NAME);
  expect(expiresField().value).toBe(EXPIRES);
  expect(scopeBox().getAttribute("aria-checked")).toBe("true");
  expect(isDisabled(createButton())).toBe(false);
}

beforeEach(() => {
  unhandledRejections.length = 0;
  api.get.mockReset();
  api.post.mockReset();
  api.del.mockReset();
  api.get.mockResolvedValue(listOk([]));
  stubApiFetch({
    [`GET ${LIST_PATH}`]: async () => toReply(await api.get()),
    [`POST ${LIST_PATH}`]: async (call) => toReply(await api.post(LIST_PATH, call.body)),
    [`DELETE ${DELETE_PATH}`]: async () => toReply(await api.del(DELETE_PATH)),
  });
  vi.spyOn(console, "error").mockImplementation(() => {});
  process.on("unhandledRejection", onUnhandledRejection);
});

afterEach(() => {
  vi.useRealTimers();
  toast.dismiss();
  cleanup();
  process.off("unhandledRejection", onUnhandledRejection);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  expect(unhandledRejections).toEqual([]);
});

describe("ApiTokens request failures", () => {
  it("shows a list failure instead of an empty account after an HTTP error, then Retry loads the empty account", async () => {
    api.get.mockResolvedValueOnce(listErr());
    api.get.mockResolvedValueOnce(listOk([]));
    renderTokens();

    await waitFor(() => {
      expectText(LOAD_TITLE);
      expectText(LOAD_INITIAL);
    });
    expect(screen.queryByText(EMPTY)).toBeNull();
    expect(screen.queryByRole("button", { name: "Revoke token" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(screen.getByText(EMPTY)).toBeTruthy();
    });
    expect(screen.queryByText(LOAD_TITLE)).toBeNull();
  });

  it("keeps an empty HTTP error body as a list failure", async () => {
    api.get.mockResolvedValueOnce(emptyHttpFailure());
    renderTokens();

    await waitFor(() => {
      expectText(LOAD_TITLE);
      expectText(LOAD_INITIAL);
    });
    expect(screen.queryByText(EMPTY)).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("shows a list failure after a rejected list request, then Retry shows the token", async () => {
    api.get.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    api.get.mockResolvedValueOnce(listOk([knownToken()]));
    renderTokens();

    await waitFor(() => {
      expectText(LOAD_TITLE);
      expectText(LOAD_INITIAL);
    });
    expect(screen.queryByText(EMPTY)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    });
    expect(screen.queryByText(LOAD_TITLE)).toBeNull();
    expect(screen.queryByText(EMPTY)).toBeNull();
  });

  it("keeps a known token after a background list failure, then Retry clears the failure", async () => {
    api.get.mockResolvedValueOnce(listOk([knownToken()]));
    api.get.mockResolvedValueOnce(listErr());
    const { qc } = renderTokens();

    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    await qc.invalidateQueries({ queryKey: ["users", "me", "tokens"] });

    await waitFor(() => {
      expectText(LOAD_TITLE);
      expectText(LOAD_BACKGROUND);
    });
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(screen.queryByText(EMPTY)).toBeNull();
    expect(isDisabled(revokeButton())).toBe(false);

    api.get.mockResolvedValue(listOk([knownToken()]));
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(screen.queryByText(LOAD_TITLE)).toBeNull();
    });
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(screen.queryByText(EMPTY)).toBeNull();
  });

  it("keeps the create form usable after a rejected create and does not send another request until the user retries", async () => {
    let releaseRetry: (value: ReturnType<typeof createdToken>) => void = () => {
      throw new Error("Create retry was not armed");
    };
    api.get.mockResolvedValue(listOk([]));
    api.post.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    api.post.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          releaseRetry = resolve;
        }),
    );
    renderTokens();
    expect(await screen.findByText(EMPTY)).toBeTruthy();

    await openCreateDialog();
    fillCreateForm();
    fireEvent.click(createButton());

    await waitFor(() => {
      expectCreateFailure(CREATE_TRANSPORT);
    });
    expectCreateFormIntact();
    expect(postCount()).toBe(1);
    expect(screen.queryByDisplayValue(SYNTHETIC_TOKEN)).toBeNull();
    expect(within(createDialog()).queryByText(CREATE_HTTP)).toBeNull();

    fireEvent.click(createButton());

    await waitFor(() => {
      expect(within(createDialog()).queryByText(CREATE_TRANSPORT)).toBeNull();
    });
    expect(postCount()).toBe(2);
    expect(nameField().value).toBe(TOKEN_NAME);
    expect(expiresField().value).toBe(EXPIRES);
    expect(scopeBox().getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByDisplayValue(SYNTHETIC_TOKEN)).toBeNull();

    releaseRetry(createdToken());

    await waitFor(() => {
      expect(screen.getByDisplayValue(SYNTHETIC_TOKEN)).toBeTruthy();
    });
    expect(postCount()).toBe(2);
    expect(screen.queryByText("Create API Token")).toBeNull();
  });

  it("keeps a create failure in the dialog after the toast lifetime", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.get.mockResolvedValue(listOk([]));
    api.post.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderTokens();
    expect(await screen.findByText(EMPTY)).toBeTruthy();

    await openCreateDialog();
    fillCreateForm();
    fireEvent.click(createButton());

    await waitFor(() => {
      expectCreateFailure(CREATE_TRANSPORT);
    });

    await advancePastToastLifetime();

    expectCreateFailure(CREATE_TRANSPORT);
    expectCreateFormIntact();
    expect(postCount()).toBe(1);
    expect(screen.queryByDisplayValue(SYNTHETIC_TOKEN)).toBeNull();
  });

  it("dismisses a create failure without another request", async () => {
    api.get.mockResolvedValue(listOk([]));
    api.post.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderTokens();
    expect(await screen.findByText(EMPTY)).toBeTruthy();

    await openCreateDialog();
    fillCreateForm();
    fireEvent.click(createButton());

    await waitFor(() => {
      expectCreateFailure(CREATE_TRANSPORT);
    });

    fireEvent.click(within(createDialog()).getByRole("button", { name: "Dismiss" }));

    expect(within(createDialog()).queryByText(CREATE_TRANSPORT)).toBeNull();
    expect(postCount()).toBe(1);
    expectCreateFormIntact();
  });

  it("keeps the create form usable after an HTTP create failure and does not send another request until the user retries", async () => {
    api.get.mockResolvedValue(listOk([]));
    api.post.mockResolvedValueOnce({ data: undefined, error: { detail: "rejected" } });
    api.post.mockResolvedValueOnce(createdToken());
    renderTokens();
    expect(await screen.findByText(EMPTY)).toBeTruthy();

    await openCreateDialog();
    fillCreateForm();
    fireEvent.click(createButton());

    await waitFor(() => {
      expectCreateFailure(CREATE_HTTP);
    });
    expectCreateFormIntact();
    expect(postCount()).toBe(1);
    expect(within(createDialog()).queryByText(CREATE_TRANSPORT)).toBeNull();
    expect(screen.queryByDisplayValue(SYNTHETIC_TOKEN)).toBeNull();

    fireEvent.click(createButton());

    await waitFor(() => {
      expect(screen.getByDisplayValue(SYNTHETIC_TOKEN)).toBeTruthy();
    });
    expect(postCount()).toBe(2);
  });

  it("shows a create failure for an empty HTTP error body and does not send another request", async () => {
    api.get.mockResolvedValue(listOk([]));
    api.post.mockResolvedValueOnce(emptyHttpFailure());
    renderTokens();
    expect(await screen.findByText(EMPTY)).toBeTruthy();

    await openCreateDialog();
    fillCreateForm();
    fireEvent.click(createButton());

    await waitFor(() => {
      expectCreateFailure(CREATE_HTTP);
    });
    expectCreateFormIntact();
    expect(postCount()).toBe(1);
    expect(within(createDialog()).queryByText(CREATE_TRANSPORT)).toBeNull();
    expect(screen.queryByDisplayValue(SYNTHETIC_TOKEN)).toBeNull();
  });

  it("shows a revoke failure for an empty HTTP error body and does not show success", async () => {
    api.get.mockResolvedValue(listOk([knownToken()]));
    api.del.mockResolvedValueOnce(emptyHttpFailure());
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectRevokeFailure(REVOKE_HTTP);
    });
    expect(screen.queryByText(`Revoked "${TOKEN_NAME}"`)).toBeNull();
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(isDisabled(revokeButton())).toBe(false);
    expect(deleteCount()).toBe(1);
    expect(within(tokenRow()).queryByText(REVOKE_TRANSPORT)).toBeNull();
  });

  it("keeps the token row and revoke control usable after a rejected revoke, then a manual retry removes the token", async () => {
    let releaseRetry: (value: { error?: undefined }) => void = () => {
      throw new Error("Revoke retry was not armed");
    };
    api.get.mockResolvedValue(listOk([knownToken()]));
    api.del.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    api.del.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          releaseRetry = () => {
            api.get.mockResolvedValue(listOk([]));
            resolve({ error: undefined });
          };
        }),
    );
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectRevokeFailure(REVOKE_TRANSPORT);
    });
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(isDisabled(revokeButton())).toBe(false);
    expect(deleteCount()).toBe(1);
    expect(screen.queryByText(`Revoked "${TOKEN_NAME}"`)).toBeNull();
    expect(within(tokenRow()).queryByText(REVOKE_HTTP)).toBeNull();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expect(within(tokenRow()).queryByText(REVOKE_TRANSPORT)).toBeNull();
    });
    expect(deleteCount()).toBe(2);
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(screen.queryByText(`Revoked "${TOKEN_NAME}"`)).toBeNull();

    releaseRetry({ error: undefined });

    await waitFor(() => {
      expectText(`Revoked "${TOKEN_NAME}"`);
    });
    expect(deleteCount()).toBe(2);
    await waitFor(() => {
      expect(screen.queryByText(TOKEN_NAME)).toBeNull();
    });
    expect(screen.getByText(EMPTY)).toBeTruthy();
  });

  it("keeps a revoke failure on the token row after the toast lifetime", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.get.mockResolvedValue(listOk([knownToken()]));
    api.del.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectRevokeFailure(REVOKE_TRANSPORT);
    });

    await advancePastToastLifetime();

    expectRevokeFailure(REVOKE_TRANSPORT);
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(isDisabled(revokeButton())).toBe(false);
    expect(deleteCount()).toBe(1);
    expect(screen.queryByText(`Revoked "${TOKEN_NAME}"`)).toBeNull();
  });

  it("dismisses a revoke failure without another request", async () => {
    api.get.mockResolvedValue(listOk([knownToken()]));
    api.del.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectRevokeFailure(REVOKE_TRANSPORT);
    });

    fireEvent.click(within(tokenRow()).getByRole("button", { name: "Dismiss" }));

    expect(within(tokenRow()).queryByText(REVOKE_TRANSPORT)).toBeNull();
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(isDisabled(revokeButton())).toBe(false);
    expect(deleteCount()).toBe(1);
  });

  it("keeps the token row usable after an HTTP revoke failure and does not send another request until the user retries", async () => {
    api.get.mockResolvedValue(listOk([knownToken()]));
    api.del.mockResolvedValueOnce({ error: { detail: "rejected" } });
    api.del.mockImplementationOnce(async () => {
      api.get.mockResolvedValue(listOk([]));
      return { error: undefined };
    });
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectRevokeFailure(REVOKE_HTTP);
    });
    expect(screen.getByText(TOKEN_NAME)).toBeTruthy();
    expect(isDisabled(revokeButton())).toBe(false);
    expect(deleteCount()).toBe(1);
    expect(within(tokenRow()).queryByText(REVOKE_TRANSPORT)).toBeNull();

    fireEvent.click(revokeButton());

    await waitFor(() => {
      expectText(`Revoked "${TOKEN_NAME}"`);
      expect(screen.getByText(EMPTY)).toBeTruthy();
    });
    expect(deleteCount()).toBe(2);
    expect(screen.queryByRole("button", { name: "Revoke token" })).toBeNull();
  });

  it("keeps the revealed token when creation succeeds and the list refresh fails", async () => {
    api.get.mockResolvedValueOnce(listOk([knownToken()]));
    api.get.mockResolvedValueOnce(listErr());
    api.post.mockResolvedValueOnce(createdToken());
    renderTokens();
    expect(await screen.findByText(TOKEN_NAME)).toBeTruthy();

    await openCreateDialog();
    fireEvent.change(nameField(), { target: { value: TOKEN_NAME } });
    fireEvent.click(createButton());

    await waitFor(() => {
      expect(screen.getByDisplayValue(SYNTHETIC_TOKEN)).toBeTruthy();
      expectText(CREATE_REFRESH);
    });
    expect(postCount()).toBe(1);
    expect(screen.queryByText(CREATE_HTTP)).toBeNull();
    expect(screen.queryByText(CREATE_TRANSPORT)).toBeNull();
    expect(screen.queryByText("Create API Token")).toBeNull();
    expect(screen.getAllByText(TOKEN_NAME)).toHaveLength(2);
    expect(screen.queryByText(EMPTY)).toBeNull();
    expect(screen.getByText(LOAD_TITLE)).toBeTruthy();
  });
});
