import { expect, test } from "@playwright/test";
import { installApiMock, SHELL_FEATURES } from "./fixtures";

test("sidebar primary nav is labeled Application", async ({ page }) => {
  await installApiMock(page, {
    "GET /api/v1/shows/recommended": () => ({ body: [] }),
    "GET /api/v1/movies/recommended": () => ({ body: [] }),
  });

  await page.goto("/dashboard/");
  await expect(page).not.toHaveURL(/\/login\/?$/);

  const firstGroup = page.locator("[data-slot=sidebar-group]").first();
  await expect(firstGroup).toBeVisible();
  await expect(firstGroup.locator("[data-sidebar=group-label]")).toHaveText("Application");
});

test("sidebar includes Status for superusers", async ({ page }) => {
  await installApiMock(page, {
    "GET /api/v1/shows/recommended": () => ({ body: [] }),
    "GET /api/v1/movies/recommended": () => ({ body: [] }),
    // The Encodes entry only shows while encoding is enabled.
    "GET /api/v1/features": () => ({ body: { ...SHELL_FEATURES, encodes: true } }),
  });

  await page.goto("/dashboard/");
  await expect(page).not.toHaveURL(/\/login\/?$/);

  const encodes = page.getByRole("link", { name: "Encodes", exact: true });
  await expect(encodes).toHaveAttribute("href", "/dashboard/encodes/");
  const status = page.getByRole("link", { name: "Status", exact: true });
  await status.scrollIntoViewIfNeeded();
  await expect(status).toBeVisible();
  await expect(status).toHaveAttribute("href", "/dashboard/system/status/");
});

test("status has settings-style tabs and only the breadcrumb as its title", async ({ page }) => {
  await installApiMock(page, {
    "GET /api/v1/shows/recommended": () => ({ body: [] }),
    "GET /api/v1/movies/recommended": () => ({ body: [] }),
  });

  await page.goto("/dashboard/system/status/");
  await expect(page).not.toHaveURL(/\/login\/?$/);
  await expect(page.getByRole("tab", { name: "Storage" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Database" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Scheduled Tasks" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Status", exact: true })).toHaveCount(1);
  await expect(
    page.getByText("Read-only storage, database, and scheduler snapshot for operators."),
  ).toHaveCount(0);
});
