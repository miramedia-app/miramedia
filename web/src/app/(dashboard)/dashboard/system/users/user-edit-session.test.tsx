// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast, Toaster } from "sonner";

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

const api = vi.hoisted(() => ({
  get: vi.fn(),
  patch: vi.fn(),
}));

type Outcome = { data?: unknown; error?: unknown };

/** Map a scripted outcome onto the network reply the real client sees. */
function toReply(result: Outcome): ApiReply {
  if (result.error !== undefined) return { status: 400, body: result.error };
  return { status: 200, body: result.data };
}
const mobile = vi.hoisted(() => ({ value: false }));

vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({
    user: {
      id: "admin-id",
      email: "admin@example.test",
      is_active: true,
      is_superuser: true,
      is_verified: true,
    },
    isLoading: false,
    refresh: () => undefined,
  }),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/system/users",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => mobile.value }));

// The header needs the dashboard sidebar provider; it is layout chrome, not part of this flow.
vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));

import UsersPage from "./page";

type User = {
  id: string;
  email: string;
  is_active: boolean;
  is_superuser: boolean;
  is_verified: boolean;
  last_login_at: string | null;
  movie_libraries: string[] | null;
  show_libraries: string[] | null;
};

const ADMIN: User = {
  id: "admin-id",
  email: "admin@example.test",
  is_active: true,
  is_superuser: true,
  is_verified: true,
  last_login_at: null,
  movie_libraries: null,
  show_libraries: null,
};
const ALPHA: User = {
  id: "alpha-id",
  email: "alpha@example.test",
  is_active: true,
  is_superuser: false,
  is_verified: true,
  last_login_at: null,
  movie_libraries: null,
  show_libraries: null,
};
const BRAVO: User = {
  id: "bravo-id",
  email: "bravo@example.test",
  is_active: true,
  is_superuser: false,
  is_verified: false,
  last_login_at: null,
  movie_libraries: null,
  show_libraries: null,
};

const NEW_EMAIL = "alpha-renamed@example.test";
const NEW_PASSWORD = "synthetic-pass";
const ALPHA_SUCCESS = `User ${ALPHA.email} updated successfully.`;
const ALPHA_FAILURE = `Failed to update user ${ALPHA.email}`;
const REFRESH_WARNING = "User saved, but the user list could not be refreshed.";

let users: User[] = [];
const escapedErrors: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  escapedErrors.push(reason);
}

function onWindowError(event: Event) {
  const errorEvent = event as ErrorEvent;
  escapedErrors.push(errorEvent.error ?? errorEvent.message);
  event.preventDefault();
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

function listResponse() {
  return Promise.resolve({ data: users.map((u) => ({ ...u })), error: undefined });
}

function newClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function renderPage(qc = newClient()) {
  const view = render(
    <QueryClientProvider client={qc}>
      <UsersPage />
    </QueryClientProvider>,
  );
  return { qc, ...view };
}

async function renderLoaded(qc?: QueryClient) {
  const view = renderPage(qc);
  await screen.findByText(ALPHA.email);
  return view;
}

function dialog() {
  return screen.getByRole("dialog", { name: "Edit User" });
}

function queryDialog() {
  return screen.queryByRole("dialog", { name: "Edit User" });
}

function emailField() {
  return within(dialog()).getByLabelText("Email") as HTMLInputElement;
}

function passwordField() {
  return within(dialog()).getByLabelText("Password") as HTMLInputElement;
}

function switchFor(label: string) {
  return within(dialog()).getByRole("switch", { name: label }) as HTMLElement;
}

function saveButton() {
  return within(dialog()).getByRole("button", { name: /^Sav(e|ing)/ }) as HTMLButtonElement;
}

function cancelButton() {
  return within(dialog()).getByRole("button", { name: "Cancel" }) as HTMLButtonElement;
}

function isDisabled(control: HTMLElement) {
  return (
    (control as HTMLButtonElement).disabled ||
    control.getAttribute("aria-disabled") === "true" ||
    control.hasAttribute("data-disabled")
  );
}

function rowFor(email: string) {
  const row = screen
    .getAllByText(email)
    .map((el) => el.closest('[data-slot="card-row"], [role="row"]'))
    .find(Boolean);
  if (!row) throw new Error(`no row for ${email}`);
  return row as HTMLElement;
}

function openDesktopEdit(user: User) {
  fireEvent.click(within(rowFor(user.email)).getByTitle("Edit"));
}

function openMobileEdit(user: User) {
  const overflow = rowFor(user.email).querySelector('[data-slot="card-actions-overflow"]');
  if (!overflow) throw new Error(`no action sheet trigger for ${user.email}`);
  fireEvent.click(overflow);
  fireEvent.click(screen.getByRole("button", { name: "Edit user" }));
}

function fill(element: HTMLInputElement, value: string) {
  fireEvent.change(element, { target: { value } });
}

function pressEscape() {
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
}

function clickOutside() {
  const backdrop = document.querySelector('[data-slot="dialog-overlay"]') ?? document.body;
  fireEvent.pointerDown(backdrop);
  fireEvent.mouseDown(backdrop);
  fireEvent.click(backdrop);
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function expectPendingLocked() {
  expect(isDisabled(emailField())).toBe(true);
  expect(isDisabled(passwordField())).toBe(true);
  expect(isDisabled(switchFor("Active"))).toBe(true);
  expect(isDisabled(switchFor("Verified"))).toBe(true);
  expect(isDisabled(switchFor("Admin"))).toBe(true);
  expect(isDisabled(saveButton())).toBe(true);
  expect(isDisabled(cancelButton())).toBe(true);
}

function expectEditable() {
  expect(isDisabled(emailField())).toBe(false);
  expect(isDisabled(passwordField())).toBe(false);
  expect(isDisabled(saveButton())).toBe(false);
  expect(isDisabled(cancelButton())).toBe(false);
}

function expectCleanDraft(user: User) {
  expect(emailField().value).toBe("");
  expect(emailField().placeholder).toBe(user.email);
  expect(passwordField().value).toBe("");
  expect(switchFor("Verified").getAttribute("aria-checked")).toBe(String(user.is_verified));
}

function applyAlphaRename() {
  users = users.map((u) => (u.id === ALPHA.id ? { ...u, email: NEW_EMAIL } : u));
}

beforeEach(() => {
  escapedErrors.length = 0;
  mobile.value = false;
  users = [ADMIN, ALPHA, BRAVO];
  api.get.mockReset();
  api.patch.mockReset();
  api.get.mockImplementation(listResponse);
  stubApiFetch({
    "GET /api/v1/users": async () => toReply(await api.get()),
    "GET /api/v1/movies/libraries": () => ({ body: [{ name: "Kids" }] }),
    "GET /api/v1/movies/facets": () => ({
      body: { libraries: ["Default", "Old films"], genres: [], decades: [] },
    }),
    [`PATCH /api/v1/users/${ALPHA.id}`]: async (call) =>
      toReply(await api.patch(`/api/v1/users/${ALPHA.id}`, { body: call.body })),
  });
  vi.spyOn(console, "error").mockImplementation(() => {});
  process.on("unhandledRejection", onUnhandledRejection);
  window.addEventListener("error", onWindowError);
  render(<Toaster />);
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

describe("Edit User session", () => {
  it("locks the session while a save for A is pending and gives B a clean draft afterwards", async () => {
    await renderLoaded();
    const patch = deferred<{ data: unknown; error: unknown }>();
    api.patch.mockReturnValueOnce(patch.promise);

    openDesktopEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    fill(passwordField(), NEW_PASSWORD);
    fireEvent.click(saveButton());

    expectPendingLocked();
    expect(within(dialog()).getByRole("status").textContent).toMatch(/Saving/);
    expect(within(dialog()).queryByRole("button", { name: "Close" })).toBeNull();

    pressEscape();
    clickOutside();
    fireEvent.click(cancelButton());
    openDesktopEdit(BRAVO);
    fill(emailField(), "late@example.test");
    fireEvent.click(switchFor("Admin"));
    await settle();

    expect(queryDialog()).not.toBeNull();
    expect(emailField().placeholder).toBe(ALPHA.email);
    expect(emailField().value).toBe(NEW_EMAIL);
    expect(switchFor("Admin").getAttribute("aria-checked")).toBe("false");
    expectPendingLocked();

    applyAlphaRename();
    await act(async () => patch.resolve({ data: {}, error: undefined }));

    await waitFor(() => expect(queryDialog()).toBeNull());
    expect(await screen.findByText(ALPHA_SUCCESS)).toBeTruthy();
    expect(await screen.findByText(NEW_EMAIL)).toBeTruthy();
    expect(api.patch).toHaveBeenCalledTimes(1);
    expect(api.patch).toHaveBeenCalledWith(`/api/v1/users/${ALPHA.id}`, {
      body: {
        is_verified: true,
        is_active: true,
        is_superuser: false,
        movie_libraries: null,
        show_libraries: null,
        password: NEW_PASSWORD,
        email: NEW_EMAIL,
      },
    });

    openDesktopEdit(BRAVO);
    expectCleanDraft(BRAVO);
    expectEditable();
    fill(emailField(), "bravo-draft@example.test");
    await settle();
    expect(queryDialog()).not.toBeNull();
    expect(emailField().value).toBe("bravo-draft@example.test");
  });

  it("saves the libraries that the user can see", async () => {
    await renderLoaded();
    api.patch.mockResolvedValueOnce({ data: {}, error: undefined });
    openDesktopEdit(ALPHA);
    fireEvent.click(switchFor("All movie libraries"));
    const box = (name: string) => within(dialog()).findByRole("checkbox", { name });
    // A library without a setting still has titles.
    expect(await box("Old films")).toBeTruthy();
    fireEvent.click(await box("Kids"));
    fireEvent.click(saveButton());
    await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
    expect(api.patch.mock.calls[0]?.[1].body).toMatchObject({
      movie_libraries: ["Kids"],
      show_libraries: null,
    });
  });

  it("commits one update for a same-tick duplicate Save", async () => {
    await renderLoaded();
    const patch = deferred<{ data: unknown; error: unknown }>();
    api.patch.mockReturnValue(patch.promise);

    openDesktopEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    const save = saveButton();
    act(() => {
      save.click();
      save.click();
    });
    fireEvent.click(saveButton());

    expect(api.patch).toHaveBeenCalledTimes(1);
    expectPendingLocked();
    pressEscape();
    expect(queryDialog()).not.toBeNull();

    applyAlphaRename();
    await act(async () => patch.resolve({ data: {}, error: undefined }));

    await waitFor(() => expect(queryDialog()).toBeNull());
    expect(await screen.findByText(NEW_EMAIL)).toBeTruthy();
    expect(screen.queryByText(ALPHA.email)).toBeNull();
    expect(screen.getAllByText(ALPHA_SUCCESS)).toHaveLength(1);
    expect(api.patch).toHaveBeenCalledTimes(1);
  });

  it("keeps the session locked until the scoped list refresh settles", async () => {
    await renderLoaded();
    api.patch.mockResolvedValueOnce({ data: {}, error: undefined });
    const refresh = deferred<{ data: unknown; error: unknown }>();

    openDesktopEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    applyAlphaRename();
    api.get.mockReturnValueOnce(refresh.promise);
    fireEvent.click(saveButton());

    expect(await screen.findByText(ALPHA_SUCCESS)).toBeTruthy();
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    expectPendingLocked();
    pressEscape();
    await settle();
    expect(queryDialog()).not.toBeNull();

    await act(async () =>
      refresh.resolve({ data: users.map((u) => ({ ...u })), error: undefined }),
    );

    await waitFor(() => expect(queryDialog()).toBeNull());
    expect(screen.getByText(NEW_EMAIL)).toBeTruthy();
    expect(screen.getAllByText(ALPHA_SUCCESS)).toHaveLength(1);

    openDesktopEdit(BRAVO);
    expectCleanDraft(BRAVO);
  });

  it.each([
    ["returned API error", () => api.patch.mockResolvedValueOnce({ data: undefined, error: {} })],
    ["thrown transport error", () => api.patch.mockRejectedValueOnce(new TypeError("boom"))],
  ])("keeps the draft after a %s and lets a retry succeed", async (_label, failOnce) => {
    await renderLoaded();
    failOnce();

    openDesktopEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    fill(passwordField(), NEW_PASSWORD);
    fireEvent.click(saveButton());

    expect(await screen.findByText(ALPHA_FAILURE)).toBeTruthy();
    await waitFor(() => expectEditable());
    expect(screen.queryByText("boom")).toBeNull();
    expect(emailField().placeholder).toBe(ALPHA.email);
    expect(emailField().value).toBe(NEW_EMAIL);
    expect(passwordField().value).toBe(NEW_PASSWORD);

    api.patch.mockResolvedValueOnce({ data: {}, error: undefined });
    applyAlphaRename();
    fireEvent.click(saveButton());

    await waitFor(() => expect(queryDialog()).toBeNull());
    expect(await screen.findByText(ALPHA_SUCCESS)).toBeTruthy();
    expect(await screen.findByText(NEW_EMAIL)).toBeTruthy();
    expect(api.patch).toHaveBeenCalledTimes(2);
  });

  it.each([
    [
      "failed list GET",
      () => api.get.mockResolvedValueOnce({ data: undefined, error: { detail: "x" } }),
    ],
    ["thrown invalidation", () => api.get.mockRejectedValueOnce(new TypeError("offline"))],
  ])(
    "reports a confirmed save separately from a %s and recovers via Retry",
    async (_l, failRefresh) => {
      await renderLoaded();
      api.patch.mockResolvedValueOnce({ data: {}, error: undefined });

      openDesktopEdit(ALPHA);
      fill(emailField(), NEW_EMAIL);
      failRefresh();
      fireEvent.click(saveButton());

      expect(await screen.findByText(REFRESH_WARNING)).toBeTruthy();
      await waitFor(() => expect(queryDialog()).toBeNull());
      expect(screen.getAllByText(ALPHA_SUCCESS)).toHaveLength(1);
      expect(screen.queryByText(ALPHA_FAILURE)).toBeNull();
      // The rows of the last load stay on the page.
      expect(screen.getByText("Failed to refresh users")).toBeTruthy();
      expect(screen.getByText(BRAVO.email)).toBeTruthy();

      applyAlphaRename();
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));

      expect(await screen.findByText(NEW_EMAIL)).toBeTruthy();
      expect(api.patch).toHaveBeenCalledTimes(1);

      openDesktopEdit(BRAVO);
      expectCleanDraft(BRAVO);
      expectEditable();
    },
  );

  it.each([
    ["desktop", false],
    ["mobile", true],
  ])("resets the draft on every idle close route (%s)", async (_label, isMobile) => {
    mobile.value = isMobile;
    await renderLoaded();
    const open = isMobile ? openMobileEdit : openDesktopEdit;
    const closes: Array<[string, () => void]> = [
      ["Cancel", () => fireEvent.click(cancelButton())],
      ["Escape", pressEscape],
      ["Close", () => fireEvent.click(within(dialog()).getByRole("button", { name: "Close" }))],
    ];

    for (const [, close] of closes) {
      open(ALPHA);
      expectCleanDraft(ALPHA);
      fill(emailField(), NEW_EMAIL);
      fill(passwordField(), NEW_PASSWORD);
      fireEvent.click(switchFor("Verified"));
      await settle();
      close();
      await waitFor(() => expect(queryDialog()).toBeNull());
    }

    open(ALPHA);
    expectCleanDraft(ALPHA);
    fireEvent.click(cancelButton());
    await waitFor(() => expect(queryDialog()).toBeNull());
    open(BRAVO);
    expectCleanDraft(BRAVO);
    expect(api.patch).not.toHaveBeenCalled();
  });

  it("opens from the mobile action sheet and blocks a second mobile open while pending", async () => {
    mobile.value = true;
    await renderLoaded();
    const patch = deferred<{ data: unknown; error: unknown }>();
    api.patch.mockReturnValueOnce(patch.promise);

    openMobileEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    fireEvent.click(saveButton());
    expectPendingLocked();

    openMobileEdit(BRAVO);
    await settle();
    expect(emailField().placeholder).toBe(ALPHA.email);
    expect(emailField().value).toBe(NEW_EMAIL);

    applyAlphaRename();
    await act(async () => patch.resolve({ data: {}, error: undefined }));
    await waitFor(() => expect(queryDialog()).toBeNull());

    openMobileEdit(BRAVO);
    expectCleanDraft(BRAVO);
    expectEditable();
  });

  it("drops a late completion after unmount and gives a remounted page an independent session", async () => {
    const qc = newClient();
    const first = await renderLoaded(qc);
    const patch = deferred<{ data: unknown; error: unknown }>();
    api.patch.mockReturnValueOnce(patch.promise);

    openDesktopEdit(ALPHA);
    fill(emailField(), NEW_EMAIL);
    fireEvent.click(saveButton());
    first.unmount();

    await renderLoaded(qc);
    openDesktopEdit(BRAVO);
    fill(emailField(), "bravo-draft@example.test");
    await settle();

    applyAlphaRename();
    await act(async () => patch.resolve({ data: {}, error: undefined }));
    await settle();

    expect(screen.queryByText(ALPHA_SUCCESS)).toBeNull();
    expect(emailField().placeholder).toBe(BRAVO.email);
    expect(emailField().value).toBe("bravo-draft@example.test");
    expectEditable();
  });
});
