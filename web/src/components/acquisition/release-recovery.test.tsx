// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { stubApiFetch } from "@/test-utils/api-fetch";
import { AcquisitionExplanation } from "./acquisition-explanation";

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

const target = { context: "movie" as const, media_id: "11111111-1111-4111-8111-111111111111" };
const prefix = "POST /api/v1/torrents/acquisition-recovery/";
const revision = "a".repeat(64);
const review_id = "22222222-2222-4222-8222-222222222222";

function routes() {
  return stubApiFetch({
    [prefix + "preview"]: () => ({
      body: { action: "retry_import", reason: "Original video found.", revision },
    }),
    [prefix + "review"]: () => ({ body: { review_id, expires_at: "2030-01-01T00:00:00Z" } }),
    [prefix + "execute"]: () => ({ body: { message: "Retry accepted." } }),
  });
}

beforeEach(() => {
  Object.assign(globalThis, { BASE_UI_ANIMATIONS_DISABLED: true });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function openReview() {
  fireEvent.click(screen.getByRole("button", { name: "Preview recovery" }));
  fireEvent.click(await screen.findByRole("button", { name: "Review" }));
  return screen.findByRole("button", { name: "Confirm" });
}

it("never acts during preview or after cancellation or a change of selection", async () => {
  const api = routes();
  const { rerender } = render(<AcquisitionExplanation target={target} />);
  fireEvent.click(screen.getByRole("button", { name: "Preview recovery" }));
  await screen.findByText("Original video found.");
  expect(api.calls.map((call) => call.path)).toEqual([
    "/api/v1/torrents/acquisition-recovery/preview",
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await openReview();
  rerender(<AcquisitionExplanation target={{ ...target, media_id: review_id }} />);
  expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  expect(api.callsTo(prefix + "execute")).toHaveLength(0);
});

it("executes only the exact reviewed action once", async () => {
  const api = routes();
  render(<AcquisitionExplanation target={target} />);
  const button = await openReview();
  fireEvent.click(button);
  fireEvent.click(button);
  await screen.findByText("Retry accepted.");
  expect(api.callsTo(prefix + "review")[0]?.body).toEqual({ target, revision });
  expect(api.callsTo(prefix + "execute").map((call) => call.body)).toEqual([{ target, review_id }]);
});

it("opens normal search only on request and never accepts an old approval", async () => {
  const api = routes();
  api.routes[prefix + "preview"] = () => ({
    body: { action: "find_another_release", reason: "Release blocked.", revision: null },
  });
  let searches = 0;
  render(
    <AcquisitionExplanation
      target={target}
      onFindReplacement={() => {
        searches++;
      }}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Preview recovery" }));
  await screen.findByText("Release blocked.");
  expect(searches).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  expect(searches).toBe(1);
  expect(api.callsTo(prefix + "execute")).toHaveLength(0);
});
