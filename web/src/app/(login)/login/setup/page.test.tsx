// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { toast, Toaster } from "sonner";

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

/** The visited path. `router.replace` changes it, so a redirect shows the real target page. */
const nav = vi.hoisted(() => ({ path: "", go: (_path: string) => {} }));

vi.mock("next/navigation", () => {
  const router = { replace: (path: string) => nav.go(path) };
  return { useRouter: () => router };
});

import LoginPage from "../page";
import SignupPage from "../signup/page";
import SetupPage from "./page";

const EMAIL = "owner@example.test";
const PASSWORD = "fixture-password-not-a-secret";
const STATUS = "GET /api/v1/auth/setup";
const CREATE = "POST /api/v1/auth/setup";
const METADATA = "GET /api/v1/auth/metadata";

const pages: Record<string, React.ComponentType> = {
  "/login": LoginPage,
  "/login/signup": SignupPage,
  "/login/setup": SetupPage,
};

let api: ReturnType<typeof stubApiFetch>;

function App({ start }: { start: string }) {
  const [path, setPath] = React.useState(start);
  nav.path = path;
  nav.go = setPath;
  const Page = pages[path];
  return <Page />;
}

function visit(path: string) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 60_000 } },
  });
  render(
    <QueryClientProvider client={client}>
      <App start={path} />
      <Toaster />
    </QueryClientProvider>,
  );
}

function setupRequired(value: boolean) {
  api.routes[STATUS] = () => ({ body: { setup_required: value } });
}

function metadata(body: object) {
  api.routes[METADATA] = () => ({
    body: { oauth_providers: [], allow_registration: false, password_login: true, ...body },
  });
}

const createButton = () =>
  screen.getByRole("button", { name: "Create administrator" }) as HTMLButtonElement;
const queryCreateButton = () => screen.queryByRole("button", { name: "Create administrator" });
const findLoginButton = () => screen.findByRole("button", { name: "Login" });

function fill(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

async function submitSetup(reply: () => ApiReply) {
  setupRequired(true);
  api.routes[CREATE] = reply;
  visit("/login/setup");
  await screen.findByRole("button", { name: "Create administrator" });
  fill("Email", EMAIL);
  fill("Password", PASSWORD);
  fill("Confirm Password", PASSWORD);
  fireEvent.click(createButton());
}

beforeEach(() => {
  api = stubApiFetch();
  metadata({});
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("setup redirects", () => {
  it.each(["/login", "/login/signup"])("sends a visitor of %s to setup", async (path) => {
    setupRequired(true);
    metadata({ allow_registration: true });
    visit(path);

    await screen.findByRole("button", { name: "Create administrator" });
    expect(nav.path).toBe("/login/setup");
  });

  it("sends a visitor of setup to sign-in once an account exists", async () => {
    setupRequired(false);
    visit("/login/setup");

    await findLoginButton();
    expect(nav.path).toBe("/login");
  });

  it.each(["/login", "/login/signup", "/login/setup"])(
    "shows no form on %s before the status arrives",
    async (path) => {
      let answer!: (reply: ApiReply) => void;
      api.routes[STATUS] = () => new Promise<ApiReply>((resolve) => (answer = resolve));
      metadata({ allow_registration: true });
      visit(path);

      await waitFor(() => expect(api.callsTo(METADATA)).toHaveLength(1));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(screen.queryByLabelText("Email")).toBeNull();

      answer({ body: { setup_required: path === "/login/setup" } });
      expect(await screen.findByLabelText("Email")).toBeTruthy();
      expect(nav.path).toBe(path);
    },
  );

  it.each([
    ["an HTTP error", () => ({ status: 500, body: { detail: "broken" } })],
    [
      "a network error",
      () => {
        throw new TypeError("Failed to fetch");
      },
    ],
  ])("keeps sign-in available after %s", async (_name, reply) => {
    api.routes[STATUS] = reply;
    visit("/login");

    await findLoginButton();
    expect(nav.path).toBe("/login");
  });
});

describe("setup form", () => {
  it("accepts only equal, non-empty passwords", async () => {
    setupRequired(true);
    visit("/login/setup");
    await screen.findByRole("button", { name: "Create administrator" });
    fill("Email", EMAIL);
    expect(createButton().disabled).toBe(true);

    fill("Password", PASSWORD);
    fill("Confirm Password", "something-else");
    expect(screen.getByText("Passwords do not match.")).toBeTruthy();
    expect(createButton().disabled).toBe(true);

    fill("Confirm Password", PASSWORD);
    expect(screen.queryByText("Passwords do not match.")).toBeNull();
    expect(createButton().disabled).toBe(false);
  });

  it("does not send an invalid email address", async () => {
    setupRequired(true);
    visit("/login/setup");
    await screen.findByRole("button", { name: "Create administrator" });
    fill("Email", "not-an-email");
    fill("Password", PASSWORD);
    fill("Confirm Password", PASSWORD);
    fireEvent.click(createButton());

    expect(api.callsTo(CREATE)).toHaveLength(0);
  });

  it("creates the administrator, then shows an empty sign-in form and a success message", async () => {
    await submitSetup(() => ({ status: 201, body: { id: "1", email: EMAIL } }));

    await findLoginButton();
    expect(nav.path).toBe("/login");
    expect(api.callsTo(CREATE).map((call) => call.body)).toEqual([
      { email: EMAIL, password: PASSWORD },
    ]);
    expect(
      await screen.findByText("Administrator account created! You can now log in."),
    ).toBeTruthy();
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
  });

  it("goes to sign-in when another visitor completed the setup first", async () => {
    await submitSetup(() => ({ status: 409, body: { detail: "SETUP_ALREADY_COMPLETE" } }));

    await findLoginButton();
    expect(nav.path).toBe("/login");
    expect(screen.queryByText("Administrator account created! You can now log in.")).toBeNull();
  });

  it("shows the refused-password reason at the password field until it changes", async () => {
    const reason = "Password must be at least 8 characters";
    await submitSetup(() => ({
      status: 400,
      body: { detail: { code: "SETUP_INVALID_PASSWORD", reason } },
    }));

    const message = await screen.findByText(reason);
    const field = screen.getByLabelText("Password");
    expect(field.getAttribute("aria-describedby")).toBe(message.id);
    expect(field.getAttribute("aria-invalid")).toBe("true");

    fill("Password", `${PASSWORD}-longer`);
    expect(screen.queryByText(reason)).toBeNull();
  });

  it.each<[string, () => ApiReply, string]>([
    [
      "422",
      () => ({ status: 422, body: { detail: [{ loc: ["body", "email"], msg: "invalid" }] } }),
      "Enter a valid email address.",
    ],
    [
      "429",
      () => ({ status: 429, body: { detail: "Too many requests. Try again in 30s." } }),
      "Too many requests. Try again in 30s.",
    ],
    [
      "403",
      () => ({
        status: 403,
        body: { detail: "Password login is disabled; sign in with OpenID Connect" },
      }),
      "Password login is disabled; sign in with OpenID Connect",
    ],
    ["500", () => ({ status: 500 }), "Could not create the administrator account."],
    [
      "a network error",
      () => {
        throw new TypeError("Failed to fetch");
      },
      "Unable to reach server. Please try again.",
    ],
  ])("shows an error and keeps the form after %s", async (_name, reply, message) => {
    await submitSetup(reply);

    expect(await screen.findByText(message)).toBeTruthy();
    await waitFor(() => expect(createButton().disabled).toBe(false));
    expect((screen.getByLabelText("Email") as HTMLInputElement).value).toBe(EMAIL);
    expect(nav.path).toBe("/login/setup");
  });
});

describe("install with password and provider sign-in", () => {
  it("offers the provider to a member of an administrator group under the form", async () => {
    setupRequired(true);
    metadata({ oauth_providers: ["ExampleOIDC"] });
    visit("/login/setup");

    expect(await screen.findByRole("button", { name: "Login with ExampleOIDC" })).toBeTruthy();
    expect(screen.getByText(/member of an administrator group/)).toBeTruthy();
    expect(createButton()).toBeTruthy();
  });

  it("shows no provider text when no provider is configured", async () => {
    setupRequired(true);
    visit("/login/setup");

    await screen.findByRole("button", { name: "Create administrator" });
    expect(screen.queryByRole("button", { name: /^Login with/ })).toBeNull();
    expect(screen.queryByText(/member of an administrator group/)).toBeNull();
  });
});

describe("provider-only install", () => {
  it("explains provider sign-in and shows no password form", async () => {
    setupRequired(true);
    metadata({ oauth_providers: ["ExampleOIDC"], password_login: false });
    visit("/login/setup");

    expect(await screen.findByRole("button", { name: "Login with ExampleOIDC" })).toBeTruthy();
    expect(screen.getByText(/member of an administrator group/)).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Read the authentication guide" }).getAttribute("href"),
    ).toBe("/docs/configuration/authentication");
    expect(queryCreateButton()).toBeNull();
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("offers Retry, not the form, when the sign-in options do not load", async () => {
    setupRequired(true);
    api.routes[METADATA] = () => ({ status: 500 });
    visit("/login/setup");

    const retry = await screen.findByRole("button", { name: "Retry" });
    expect(screen.getByRole("alert").textContent).toContain("Couldn't load sign-in options");
    expect(queryCreateButton()).toBeNull();

    metadata({ oauth_providers: ["ExampleOIDC"], password_login: false });
    fireEvent.click(retry);
    expect(await screen.findByRole("button", { name: "Login with ExampleOIDC" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(api.callsTo(METADATA)).toHaveLength(2);
  });
});
