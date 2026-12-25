// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const MOVIE_ID = "11111111-1111-4111-8111-111111111111";

vi.mock("@/hooks/use-mobile", () => ({
  useIsMobile: () => false,
}));

import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";
import { AcquisitionExplanation } from "./acquisition-explanation";

const ROUTE = "POST /api/v1/torrents/acquisition-explanations";

type PostResult = ApiReply;

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function report(rawCount: number, outcome: "accepted" | "rejected" = "accepted") {
  return {
    version: "1",
    scope: "evaluator_only",
    context: "movie",
    media_id: MOVIE_ID,
    generated_at: "2026-10-16T12:00:00Z",
    elapsed_ms: 12,
    retrieval_cache_written: rawCount > 0,
    counts_exclude_pre_evaluator_filters: true,
    raw_count: rawCount,
    explained_count: rawCount === 0 ? 0 : 1,
    omitted_count: 0,
    trace_truncated: false,
    outside_scope: [{ stage: "synthetic_preview", relation: "separate_tool", observed: false }],
    candidates:
      rawCount === 0
        ? []
        : [
            {
              candidate_id: "22222222-2222-4222-8222-222222222222",
              title: "Some Movie",
              indexer: null,
              outcome,
              rejection_stage: outcome === "rejected" ? "relevance" : null,
              final_score: 4,
              rank: outcome === "accepted" ? 1 : null,
              tied_with_count: null,
              trace_truncated: false,
              events: outcome === "accepted" ? [{ kind: "accepted" }] : [],
            },
          ],
  };
}

function success(rawCount: number, outcome: "accepted" | "rejected" = "accepted"): PostResult {
  return { body: report(rawCount, outcome) };
}

function isDisabled(button: HTMLButtonElement) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

function explainButton() {
  return screen.getByRole("button", {
    name: "Diagnose",
    hidden: true,
  }) as HTMLButtonElement;
}

beforeEach(() => {
  Object.assign(globalThis, { BASE_UI_ANIMATIONS_DISABLED: true });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it("drops a late report after cancel and starts a clear new run", async () => {
  const first = deferred<PostResult>();
  const second = deferred<PostResult>();
  const api = stubApiFetch();
  const replies = [first, second];
  api.routes[ROUTE] = () => replies.shift()!.promise;
  render(<AcquisitionExplanation target={{ context: "movie", media_id: MOVIE_ID }} />);

  fireEvent.click(explainButton());
  expect(await screen.findByText("Loading. The limit is 180 seconds.")).toBeTruthy();
  expect(isDisabled(explainButton())).toBe(true);
  expect(api.callsTo(ROUTE)).toHaveLength(1);
  expect(api.callsTo(ROUTE)[0]?.body).toEqual({
    context: "movie",
    media_id: MOVIE_ID,
    max_candidates: 50,
    max_events: 200,
  });
  expect(api.callsTo(ROUTE)[0]?.signal).toBeInstanceOf(AbortSignal);

  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.getByText("Cancelled.")).toBeTruthy();
  expect(isDisabled(explainButton())).toBe(false);
  await act(async () => {
    first.resolve(success(41));
    await first.promise;
  });
  expect(screen.queryByText(/of 41 releases/)).toBeNull();
  expect(screen.getByText("Cancelled.")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Run again" }));
  expect(await screen.findByText("Loading. The limit is 180 seconds.")).toBeTruthy();
  expect(screen.queryByText("Cancelled.")).toBeNull();
  second.resolve(success(2));
  expect(await screen.findByText(/1 of 2 releases explained: 1 accepted/)).toBeTruthy();
  expect(screen.queryByText(/of 41 releases/)).toBeNull();
  expect(screen.getByText("Rank 1, score 4")).toBeTruthy();
  expect(isDisabled(explainButton())).toBe(false);
});

it("restores the controls after an HTTP error and a transport error", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const api = stubApiFetch();
  const replies: Array<() => PostResult> = [
    () => ({ status: 504, body: { detail: "explanation_timeout" } }),
    () => {
      throw new Error("https://evil.example/passkey=ZQSECRET");
    },
  ];
  api.routes[ROUTE] = () => replies.shift()!();
  render(<AcquisitionExplanation target={{ context: "movie", media_id: MOVIE_ID }} />);

  fireEvent.click(explainButton());
  expect(await screen.findByText("Error 504. explanation_timeout")).toBeTruthy();
  expect(isDisabled(screen.getByRole("button", { name: "Run again" }) as HTMLButtonElement)).toBe(
    false,
  );

  fireEvent.click(screen.getByRole("button", { name: "Run again" }));
  expect(await screen.findByText("Error 0. explanation_failed")).toBeTruthy();
  expect(screen.queryByText(/evil\.example/)).toBeNull();
  expect(screen.queryByText(/ZQSECRET/)).toBeNull();
  expect(isDisabled(explainButton())).toBe(false);
});

it("shows a rejected report and ignores a late body after close", async () => {
  const pending = deferred<PostResult>();
  const api = stubApiFetch();
  const replies: Array<() => PostResult | Promise<PostResult>> = [
    () => success(1, "rejected"),
    () => pending.promise,
  ];
  api.routes[ROUTE] = () => replies.shift()!();
  render(<AcquisitionExplanation target={{ context: "movie", media_id: MOVIE_ID }} />);

  fireEvent.click(explainButton());
  expect(await screen.findByText("The name does not match the title. Score 4.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /download/i })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Run again" }));
  expect(await screen.findByText("Loading. The limit is 180 seconds.")).toBeTruthy();
  expect(screen.queryByText("The name does not match the title. Score 4.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  expect(isDisabled(explainButton())).toBe(false);
  await act(async () => {
    pending.resolve(success(9));
    await pending.promise;
  });
  expect(screen.queryByText(/of 9 releases/)).toBeNull();
  expect(screen.queryByText("Loading. The limit is 180 seconds.")).toBeNull();
  expect(isDisabled(explainButton())).toBe(false);
});
