// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast, Toaster } from "sonner";

const CANDIDATE_ID = "11111111-1111-1111-1111-111111111111";
const DOWNLOAD_TOKEN = "22222222-2222-2222-2222-222222222222";
const MAGNET = "magnet:?xt=urn:btih:0000000000000000000000000000000000000000&dn=Example.Show.S01";

const PARSE_RESULT = {
  download_token: DOWNLOAD_TOKEN,
  title: "Example Show S01",
  quality: 2,
  seasons: [1],
  episodes: [],
  candidates: [
    {
      media_type: "show",
      media_id: CANDIDATE_ID,
      media_name: "Example Show",
      media_year: 2020,
      confidence: 1,
      breakdown: null,
    },
  ],
};

vi.mock("@/hooks/use-mobile", () => ({
  useIsMobile: () => false,
}));

import { stubApiFetch, type ApiRoute } from "@/test-utils/api-fetch";
import { AddTorrentDialog } from "./add-torrent-dialog";

const PARSE = "POST /api/v1/torrents/manual/parse";
const DOWNLOAD = "POST /api/v1/torrents/manual/download";

let api: ReturnType<typeof stubApiFetch>;

/** Download route that answers each call from `replies` in order. */
function downloadSequence(...replies: ApiRoute[]): ApiRoute {
  const queue = [...replies];
  return (call) => {
    const next = queue.shift();
    if (!next) throw new Error("unexpected extra download call");
    return next(call);
  };
}

function renderDialog() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const invalidate = vi.spyOn(qc, "invalidateQueries");
  render(
    <QueryClientProvider client={qc}>
      <AddTorrentDialog />
      <Toaster />
    </QueryClientProvider>,
  );
  return { invalidate };
}

function downloadButton() {
  return screen.getByRole("button", { name: "Download" }) as HTMLButtonElement;
}

function isDisabled(button: HTMLButtonElement) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

function httpError(detail: string): ApiRoute {
  return () => ({ status: 409, body: { detail } });
}

function downloadSuccess(): ApiRoute {
  return () => ({ body: { id: "33333333-3333-3333-3333-333333333333" } });
}

async function openReview() {
  const view = renderDialog();
  fireEvent.click(screen.getByTestId("add-torrent-trigger"));
  fireEvent.change(await screen.findByLabelText("Magnet Link"), {
    target: { value: MAGNET },
  });
  fireEvent.click(screen.getByTestId("parse-torrent-submit"));
  await screen.findByRole("button", { name: "Download" });
  expect(screen.getAllByText("Example Show").length).toBeGreaterThan(0);
  return view;
}

function expectSelectionRemains() {
  expect(screen.getByText("Review & Download")).toBeTruthy();
  expect(screen.getAllByText("Example Show").length).toBeGreaterThan(0);
  expect((screen.getByRole("radio") as HTMLInputElement).checked).toBe(true);
}

async function expectClosedAfterRetry(invalidate: ReturnType<typeof renderDialog>["invalidate"]) {
  fireEvent.click(downloadButton());
  await waitFor(() => {
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  expect(api.callsTo(DOWNLOAD)).toHaveLength(2);
  expect(invalidate).toHaveBeenCalledTimes(1);
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ["torrents"] });
  expect(api.callsTo(DOWNLOAD)[1]?.body).toMatchObject({
    download_token: DOWNLOAD_TOKEN,
    media_type: "show",
    media_id: CANDIDATE_ID,
  });

  fireEvent.click(screen.getByTestId("add-torrent-trigger"));
  const magnet = (await screen.findByLabelText("Magnet Link")) as HTMLTextAreaElement;
  expect(magnet.value).toBe("");
  expect(screen.queryByRole("radio")).toBeNull();
}

beforeEach(() => {
  Object.assign(globalThis, { BASE_UI_ANIMATIONS_DISABLED: true });
  vi.spyOn(console, "error").mockImplementation(() => {});
  api = stubApiFetch({
    [PARSE]: () => ({ body: PARSE_RESULT }),
    [DOWNLOAD]: () => {
      throw new Error("download route not set");
    },
  });
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("manual download recovery", () => {
  it("keeps the reviewed selection while a flagged title awaits approval", async () => {
    const other = { ...PARSE_RESULT.candidates[0], media_id: "other", media_name: "Other Show" };
    api.routes[PARSE] = () => ({
      body: {
        ...PARSE_RESULT,
        flagged_title: true,
        candidates: [...PARSE_RESULT.candidates, other],
      },
    });
    const review = Promise.withResolvers<{ status: number }>();
    api.routes["POST /api/v1/torrents/acquisition-recovery/review-title"] = () => review.promise;
    await openReview();
    const candidates = screen.getAllByRole<HTMLInputElement>("radio");
    fireEvent.click(downloadButton());
    fireEvent.click(screen.getByRole("row", { name: /Other Show/ }));
    expect(candidates[0].checked).toBe(true);
    await act(async () => review.resolve({ status: 409 }));
    fireEvent.click(screen.getByRole("row", { name: /Other Show/ }));
    expect(candidates[1].checked).toBe(true);
    expect(api.callsTo(DOWNLOAD)).toHaveLength(0);
  });

  it("keeps the selected candidate after a consumed-body HTTP error, then closes on retry", async () => {
    api.routes[DOWNLOAD] = downloadSequence(httpError("Release already exists"), downloadSuccess());

    const { invalidate } = await openReview();
    fireEvent.click(downloadButton());

    await waitFor(() => {
      expect(screen.getAllByText("Download failed: Release already exists").length).toBeGreaterThan(
        0,
      );
      expect(isDisabled(downloadButton())).toBe(false);
    });
    expectSelectionRemains();
    expect(api.callsTo(DOWNLOAD)).toHaveLength(1);
    expect(invalidate).not.toHaveBeenCalled();

    await expectClosedAfterRetry(invalidate);
  });

  it("keeps the selected candidate after a rejected transport, then closes on retry", async () => {
    api.routes[DOWNLOAD] = downloadSequence(() => {
      throw new TypeError("Failed to fetch");
    }, downloadSuccess());

    const { invalidate } = await openReview();
    fireEvent.click(downloadButton());

    await waitFor(() => {
      expect(screen.getAllByText(/^Download failed: .*Failed to fetch$/).length).toBeGreaterThan(0);
      expect(isDisabled(downloadButton())).toBe(false);
    });
    expectSelectionRemains();
    expect(api.callsTo(DOWNLOAD)).toHaveLength(1);
    expect(invalidate).not.toHaveBeenCalled();

    await expectClosedAfterRetry(invalidate);
  });

  it("ignores a second download click while the request is pending", async () => {
    let resolveDownload: (value: ReturnType<ApiRoute>) => void = () => {};
    let calls = 0;
    api.routes[DOWNLOAD] = () => {
      calls += 1;
      if (calls === 1) {
        downloadButton().dispatchEvent(
          new MouseEvent("click", { bubbles: true, cancelable: true }),
        );
      }
      return new Promise((resolve) => {
        resolveDownload = resolve;
      });
    };

    const { invalidate } = await openReview();
    fireEvent.click(downloadButton());

    await waitFor(() => {
      expect(isDisabled(downloadButton())).toBe(true);
    });
    expect(calls).toBe(1);
    expect(invalidate).not.toHaveBeenCalled();

    resolveDownload({ status: 409, body: { detail: "Release already exists" } });
    await waitFor(() => {
      expect(screen.getAllByText("Download failed: Release already exists").length).toBeGreaterThan(
        0,
      );
      expect(isDisabled(downloadButton())).toBe(false);
    });
    expectSelectionRemains();
    expect(invalidate).not.toHaveBeenCalled();
  });
});
