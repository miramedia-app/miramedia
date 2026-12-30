import { expect, test } from "@playwright/test";
import { installApiMock } from "./fixtures";
import { movieId, movieSearchRoutes } from "./release-fixtures";

test("recovery can be cancelled, rejects a changed file and runs one reviewed import", async ({
  page,
}) => {
  const path = "/api/v1/torrents/acquisition-recovery";
  const revision = "a".repeat(64);
  const changedRevision = "b".repeat(64);
  const approval = "21212121-1111-4444-8222-222222222222";
  const renewed = "21212121-1111-4444-8222-222222222223";
  let latest = revision;
  let recovered = false;
  const api = await installApiMock(page, {
    ...movieSearchRoutes,
    [`POST ${path}/preview`]: () => ({
      body: recovered
        ? { action: "check_client", reason: "Import is in progress.", revision: null }
        : { action: "retry_import", reason: "Original video found.", revision: latest },
    }),
    [`POST ${path}/review`]: (req) => ({
      body: {
        review_id: req.postDataJSON().revision === revision ? approval : renewed,
        expires_at: new Date(Date.now() + 300_000).toISOString(),
      },
    }),
    [`POST ${path}/execute`]: (req) => {
      if (req.postDataJSON().review_id !== renewed) return { status: 409, body: {} };
      recovered = true;
      return { body: { message: "Import started." } };
    },
  });
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const actions = () =>
    api.calls
      .filter((c) => c.method === "POST" && c.pathname.startsWith(path))
      .map((c) => c.pathname.slice(path.length + 1));
  await page.goto(`/dashboard/movies/${movieId}/`);
  await button("Search").click();
  await button("Preview recovery").click();
  await expect(page.getByText("Original video found.")).toBeVisible();
  await button("Cancel").click();
  expect(actions()).toEqual(["preview"]);

  await button("Preview recovery").click();
  await button("Review").click();
  await expect(button("Confirm")).toBeVisible();
  latest = changedRevision;
  await button("Confirm").click();
  await expect(page.getByText(/The action changed or expired/)).toBeVisible();
  expect(recovered).toBe(false);
  await page
    .getByRole("dialog", { name: "Release recovery" })
    .getByRole("button", { name: "Close" })
    .first()
    .click();

  await button("Preview recovery").click();
  await button("Review").click();
  await button("Confirm").click();
  await expect(page.getByText("Import started.")).toBeVisible();
  await page.reload();
  await button("Search").click();
  await button("Preview recovery").click();
  await expect(page.getByText("Import is in progress.")).toBeVisible();
  await expect(button("Review")).toHaveCount(0);
  expect(actions()).toEqual([
    "preview",
    "preview",
    "review",
    "execute",
    "preview",
    "review",
    "execute",
    "preview",
  ]);
  expect(
    api.calls.filter(
      (c) =>
        c.pathname === "/api/v1/torrents/download" ||
        c.pathname === "/api/v1/torrents/search/stream",
    ),
  ).toEqual([]);
  expect(api.unhandled).toEqual([]);
});
