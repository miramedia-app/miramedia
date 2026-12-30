import { expect, test } from "@playwright/test";
import { authEntryRoutes, installApiMock, unauthorizedMe } from "./fixtures";

// Authentication entry: password login, registration gating, first-visit setup, and one OIDC
// provider — all through the rendered login card with mocked `/api/**` only.
// Non-secret fixture credentials; hard navigations stay on the local origin.

const FIXTURE_EMAIL = "auth-user@example.com";
const FIXTURE_PASSWORD = "fixture-password-not-a-secret";
const OIDC_PROVIDER = "ExampleOIDC";
/** Same-origin stub so OAuth hardNavigate never leaves the Playwright host. */
const OAUTH_AUTHORIZE_PATH = "/oauth-provider-stub";

test("authentication: password login succeeds and navigates to the dashboard", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ allowRegistration: false }),
    "POST /api/v1/auth/cookie/login": () => ({ status: 204 }),
    // Dashboard home fetches recommendations after AuthGate clears.
    "GET /api/v1/shows/recommended": () => ({ body: [] }),
    "GET /api/v1/movies/recommended": () => ({ body: [] }),
  });

  await page.goto("/login/");
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeVisible();

  await page.getByLabel("Email").fill(FIXTURE_EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIXTURE_PASSWORD);

  await Promise.all([
    page.waitForURL(/\/dashboard\/?/),
    page.getByRole("button", { name: "Login", exact: true }).click(),
  ]);

  await expect.poll(() => mock.find("POST /api/v1/auth/cookie/login")).toBeTruthy();
  const login = mock.find("POST /api/v1/auth/cookie/login");
  expect(login?.contentType).toMatch(/application\/x-www-form-urlencoded/i);
  const body = new URLSearchParams(login?.postData ?? "");
  expect(body.get("username")).toBe(FIXTURE_EMAIL);
  expect(body.get("password")).toBe(FIXTURE_PASSWORD);
  expect(body.get("scope")).toBe("");

  // Let dashboard shell + home queries settle before asserting no gaps.
  await expect.poll(() => mock.find("GET /api/v1/shows/recommended")).toBeTruthy();
  await expect.poll(() => mock.find("GET /api/v1/movies/recommended")).toBeTruthy();

  expect(mock.unhandled).toEqual([]);
});

test("authentication: rejected credentials show a recoverable error", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ me: unauthorizedMe }),
    "POST /api/v1/auth/cookie/login": () => ({
      status: 400,
      body: { detail: "LOGIN_BAD_CREDENTIALS" },
    }),
  });

  await page.goto("/login/");
  await page.getByLabel("Email").fill(FIXTURE_EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIXTURE_PASSWORD);
  await page.getByRole("button", { name: "Login", exact: true }).click();

  await expect(
    page.getByText("Login failed! Please check your credentials and try again."),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeEnabled();
  await expect(page).toHaveURL(/\/login\/?/);

  expect(mock.unhandled).toEqual([]);
});

test("authentication: an account with a second factor asks for the code", async ({ page }) => {
  await installApiMock(page, {
    ...authEntryRoutes({ me: unauthorizedMe }),
    "POST /api/v1/auth/cookie/login": (req) =>
      new URLSearchParams(req.postData() ?? "").get("code") === "123456"
        ? { status: 204 }
        : { status: 400, body: { detail: "LOGIN_SECOND_FACTOR_REQUIRED" } },
  });

  await page.goto("/login/");
  await page.getByLabel("Email").fill(FIXTURE_EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIXTURE_PASSWORD);
  await page.getByRole("button", { name: "Login", exact: true }).click();

  // The start of each login clears the query cache. The form must keep its state.
  const code = page.getByLabel("Code from your authenticator app");
  await expect(code).toBeFocused();
  await expect(page.getByLabel("Email")).toHaveValue(FIXTURE_EMAIL);
  await code.fill("123456");
  await Promise.all([
    page.waitForURL(/\/dashboard\/?/),
    page.getByRole("button", { name: "Login", exact: true }).click(),
  ]);
});

test("authentication: signup link is hidden when registration is disabled", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ allowRegistration: false, me: unauthorizedMe }),
  });

  await page.goto("/login/");
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: /sign up/i })).toHaveCount(0);

  expect(mock.unhandled).toEqual([]);
});

test("authentication: signup link appears when registration is allowed", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ allowRegistration: true, me: unauthorizedMe }),
  });

  await page.goto("/login/");
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeVisible();
  const signupLink = page.getByRole("link", { name: /sign up/i });
  await expect(signupLink).toBeVisible();
  await expect(signupLink).toHaveAttribute("href", /\/login\/signup\/?/);

  expect(mock.unhandled).toEqual([]);
});

test("authentication: OIDC provider button requests authorize and navigates locally", async ({
  page,
}) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({
      oauthProviders: [OIDC_PROVIDER],
      me: unauthorizedMe,
    }),
    "GET /api/v1/auth/oauth/authorize": () => ({
      body: { authorization_url: OAUTH_AUTHORIZE_PATH },
    }),
  });

  await page.goto("/login/");
  const oidcButton = page.getByRole("button", { name: `Login with ${OIDC_PROVIDER}` });
  await expect(oidcButton).toBeVisible();

  await page.route(OAUTH_AUTHORIZE_PATH, (route) =>
    route.fulfill({ contentType: "text/html", body: "<title>ExampleOIDC</title>" }),
  );
  await Promise.all([
    page.waitForURL(/\/oauth-provider-stub\/?/, { waitUntil: "commit" }),
    oidcButton.click(),
  ]);

  await expect.poll(() => mock.find("GET /api/v1/auth/oauth/authorize")).toBeTruthy();
  const authorize = mock.find("GET /api/v1/auth/oauth/authorize");
  // The server adds the configured extra scopes only when the request names none.
  expect(authorize?.url).not.toMatch(/scopes=/);

  expect(mock.unhandled).toEqual([]);
});

test("authentication: OIDC-only login hides the password form", async ({ page }) => {
  await installApiMock(page, {
    ...authEntryRoutes({
      oauthProviders: [OIDC_PROVIDER],
      allowRegistration: true,
      passwordLogin: false,
      me: unauthorizedMe,
    }),
  });

  await page.goto("/login/");
  await expect(page.getByRole("button", { name: `Login with ${OIDC_PROVIDER}` })).toBeVisible();
  await expect(page.getByLabel("Email")).toHaveCount(0);
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /forgot your password/i })).toHaveCount(0);
  await expect(page.getByText("Or continue with")).toHaveCount(0);
  // Sign-up creates a password account, so it is hidden too.
  await expect(page.getByRole("link", { name: /sign up/i })).toHaveCount(0);
  await page.screenshot({ path: "test-results/oidc-only-login.png" });
});

test("authentication: first visit creates the administrator, then shows sign-in", async ({
  page,
}) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ setupRequired: true, me: unauthorizedMe }),
    "POST /api/v1/auth/setup": () => ({
      status: 201,
      body: {
        id: "00000000-0000-0000-0000-000000000001",
        email: FIXTURE_EMAIL,
        is_active: true,
        is_superuser: true,
        is_verified: true,
        last_login_at: null,
      },
    }),
  });

  await page.goto("/login/");
  await expect(page).toHaveURL(/\/login\/setup\/?$/);
  const create = page.getByRole("button", { name: "Create administrator" });
  await expect(create).toBeDisabled();

  await page.getByLabel("Email").fill(FIXTURE_EMAIL);
  await page.getByLabel("Password", { exact: true }).fill(FIXTURE_PASSWORD);
  await page.getByLabel("Confirm Password").fill(FIXTURE_PASSWORD);
  await create.click();

  await expect(page).toHaveURL(/\/login\/?$/);
  await expect(page.getByText("Administrator account created! You can now log in.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeVisible();
  await expect(page.getByLabel("Password", { exact: true })).toHaveValue("");

  const setup = mock.find("POST /api/v1/auth/setup");
  expect(JSON.parse(setup?.postData ?? "")).toEqual({
    email: FIXTURE_EMAIL,
    password: FIXTURE_PASSWORD,
  });
  expect(mock.unhandled).toEqual([]);
});

test("authentication: setup goes to sign-in once an account exists", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({ me: unauthorizedMe }),
  });

  await page.goto("/login/setup/");
  await expect(page).toHaveURL(/\/login\/?$/);
  await expect(page.getByRole("button", { name: "Login", exact: true })).toBeVisible();

  expect(mock.unhandled).toEqual([]);
});

test("authentication: setup offers the provider under the password form", async ({ page }) => {
  const mock = await installApiMock(page, {
    ...authEntryRoutes({
      oauthProviders: [OIDC_PROVIDER],
      setupRequired: true,
      me: unauthorizedMe,
    }),
    "GET /api/v1/auth/oauth/authorize": () => ({
      body: { authorization_url: OAUTH_AUTHORIZE_PATH },
    }),
  });

  await page.goto("/login/");
  await expect(page).toHaveURL(/\/login\/setup\/?$/);
  await expect(page.getByRole("button", { name: "Create administrator" })).toBeVisible();
  const oidcButton = page.getByRole("button", { name: `Login with ${OIDC_PROVIDER}` });
  await expect(oidcButton).toBeVisible();
  await page.screenshot({ path: "test-results/setup-with-provider.png" });

  await Promise.all([
    page.waitForURL(/\/oauth-provider-stub\/?/, { waitUntil: "commit" }),
    oidcButton.click(),
  ]);

  expect(mock.unhandled).toEqual([]);
});

test("authentication: OIDC-only setup shows the provider and no password form", async ({
  page,
}) => {
  await installApiMock(page, {
    ...authEntryRoutes({
      oauthProviders: [OIDC_PROVIDER],
      passwordLogin: false,
      setupRequired: true,
      me: unauthorizedMe,
    }),
  });

  await page.goto("/login/setup/");
  await expect(page.getByRole("button", { name: `Login with ${OIDC_PROVIDER}` })).toBeVisible();
  await expect(page.getByLabel("Email")).toHaveCount(0);
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Read the authentication guide" })).toBeVisible();
  await page.screenshot({ path: "test-results/oidc-only-setup.png" });
});
