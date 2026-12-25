// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast, Toaster } from "sonner";
import type { PublicShow } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiCall, type ApiReply } from "@/test-utils/api-fetch";

import { AlternativeTitlesField } from "@/components/shows/alternative-titles-field";

type Show = PublicShow;
const TITLES_PATH = "/api/v1/shows/show-1/alternative-titles";
const api = { post: vi.fn<(call: ApiCall) => Promise<ApiReply>>() };
let net: ReturnType<typeof stubApiFetch>;

const SUCCESS = "Alternative titles updated";
const FAILURE = "Failed to update alternative titles";
const TRANSPORT_FAILURE = "Failed to fetch";
const REFRESH_FAILURE = "refresh failed";

const SHOW: Show = {
  id: "show-1",
  name: "The Office",
  overview: "",
  year: 2005,
  external_id: "2316",
  metadata_provider: "tmdb",
  ended: true,
  continuous_download: null,
  skipped: false,
  prune_exempt: false,
  status: "wanted",
  library: "tv",
  preferred_quality: null,
  quality_upgrades: null,
  upgrade_until_quality: null,
  quality_upgrade_checked_at: null,
  preferred_codec: null,
  subtitle_languages: null,
  original_language: null,
  vote_average: null,
  content_rating: null,
  genres: null,
  cast: null,
  alternative_titles: null,
  custom_alternative_titles: ["Office US"],
  wanted_episode_count: 0,
  downloaded_episode_count: 0,
  seasons: [],
};

const escapedErrors: unknown[] = [];

function onUnhandledRejection(reason: unknown) {
  escapedErrors.push(reason);
}

function onWindowError(event: Event) {
  const errorEvent = event as ErrorEvent;
  escapedErrors.push(errorEvent.error ?? errorEvent.message);
  event.preventDefault();
}

function renderField() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={qc}>
      <AlternativeTitlesField show={SHOW} />
      <Toaster />
    </QueryClientProvider>,
  );
  return { qc, ...view };
}

function draftField() {
  return screen.getByPlaceholderText("Add a title") as HTMLInputElement;
}

function addButton() {
  return screen.getByRole("button", { name: "Add" }) as HTMLButtonElement;
}

function removeButton(title: string) {
  return screen.queryByRole("button", { name: `Remove ${title}` }) as HTMLButtonElement | null;
}

function typeDraft(value: string) {
  fireEvent.change(draftField(), { target: { value } });
}

function saved(titles: string[]): ApiReply {
  return { body: { ...SHOW, custom_alternative_titles: titles } };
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

function expectIdle() {
  expect(draftField().disabled).toBe(false);
  for (const button of screen.queryAllByRole("button", { name: /^Remove / })) {
    expect((button as HTMLButtonElement).disabled).toBe(false);
  }
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

beforeEach(() => {
  escapedErrors.length = 0;
  api.post.mockReset();
  net = stubApiFetch({ [`POST ${TITLES_PATH}`]: (call) => api.post(call) });
  process.on("unhandledRejection", onUnhandledRejection);
  window.addEventListener("error", onWindowError);
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  process.off("unhandledRejection", onUnhandledRejection);
  window.removeEventListener("error", onWindowError);
  expect(escapedErrors).toEqual([]);
});

describe("AlternativeTitlesField", () => {
  it("keeps titles and draft when an add is rejected, then adds on a manual retry", async () => {
    const pending = deferred<ApiReply>();
    api.post.mockReturnValueOnce(pending.promise);
    api.post.mockResolvedValueOnce(saved(["Office US", "The Office US"]));

    renderField();
    typeDraft("The Office US");
    fireEvent.click(addButton());

    await waitFor(() => expect(draftField().disabled).toBe(true));
    pending.reject(new TypeError(TRANSPORT_FAILURE));

    await waitFor(() => {
      expect(screen.getByText(FAILURE)).toBeTruthy();
      expectIdle();
    });
    expect(draftField().value).toBe("The Office US");
    expect(screen.getByText("Office US")).toBeTruthy();
    expect(removeButton("The Office US")).toBeNull();
    expect(screen.queryByText(TRANSPORT_FAILURE)).toBeNull();
    expect(screen.queryByText(SUCCESS)).toBeNull();
    expect(api.post).toHaveBeenCalledTimes(1);

    await settle();
    expect(escapedErrors).toEqual([]);

    fireEvent.click(addButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(removeButton("The Office US")).toBeTruthy();
      expect(draftField().value).toBe("");
    });
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(net.calls.at(-1)).toMatchObject({
      method: "POST",
      path: TITLES_PATH,
      body: { custom_alternative_titles: ["Office US", "The Office US"] },
    });
  });

  it("keeps a title when its removal is rejected, then removes it on a manual retry", async () => {
    api.post.mockRejectedValueOnce(new TypeError(TRANSPORT_FAILURE));
    api.post.mockResolvedValueOnce(saved([]));

    renderField();
    fireEvent.click(removeButton("Office US")!);

    await waitFor(() => {
      expect(screen.getByText(FAILURE)).toBeTruthy();
      expectIdle();
    });
    expect(removeButton("Office US")).toBeTruthy();
    expect(screen.queryByText(TRANSPORT_FAILURE)).toBeNull();

    fireEvent.click(removeButton("Office US")!);

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(removeButton("Office US")).toBeNull();
    });
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(net.calls.at(-1)).toMatchObject({
      method: "POST",
      path: TITLES_PATH,
      body: { custom_alternative_titles: [] },
    });
  });

  it("shows the API error and keeps the draft when the save is refused", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    api.post.mockResolvedValueOnce({ status: 422, body: { detail: "Title too long" } });

    renderField();
    typeDraft("Office");
    fireEvent.click(addButton());

    await waitFor(() => {
      expect(screen.getByText("Title too long")).toBeTruthy();
      expectIdle();
    });
    expect(draftField().value).toBe("Office");
    expect(removeButton("Office US")).toBeTruthy();
    expect(screen.queryByText(SUCCESS)).toBeNull();
  });

  it("treats a success without a body as a failure", async () => {
    api.post.mockResolvedValueOnce({ status: 200 });

    renderField();
    typeDraft("Office");
    fireEvent.click(addButton());

    await waitFor(() => {
      expect(screen.getByText(FAILURE)).toBeTruthy();
      expectIdle();
    });
    expect(draftField().value).toBe("Office");
    expect(removeButton("Office US")).toBeTruthy();
    expect(screen.queryByText(SUCCESS)).toBeNull();
  });

  it("blocks the draft and removals while an add is pending, then shows the server's titles", async () => {
    const pending = deferred<ApiReply>();
    api.post.mockReturnValueOnce(pending.promise);

    renderField();
    typeDraft("  The Office  ");
    fireEvent.keyDown(draftField(), { key: "Enter" });

    await waitFor(() => {
      expect(draftField().disabled).toBe(true);
      expect(removeButton("Office US")!.disabled).toBe(true);
      expect(addButton().disabled).toBe(true);
    });
    fireEvent.click(removeButton("Office US")!);
    fireEvent.keyDown(draftField(), { key: "Enter" });
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(net.calls.at(-1)).toMatchObject({
      method: "POST",
      path: TITLES_PATH,
      body: { custom_alternative_titles: ["Office US", "The Office"] },
    });

    // The server drops the show's own name.
    pending.resolve(saved(["Office US"]));

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expectIdle();
    });
    expect(draftField().value).toBe("");
    expect(removeButton("Office US")).toBeTruthy();
    expect(removeButton("The Office")).toBeNull();
    expect(api.post).toHaveBeenCalledTimes(1);
  });

  it("keeps the saved result when the show cache refresh fails", async () => {
    api.post.mockResolvedValueOnce(saved(["Office US", "Office"]));

    const { qc } = renderField();
    const refresh = vi.spyOn(qc, "invalidateQueries").mockImplementationOnce(() => {
      return Promise.reject(new Error(REFRESH_FAILURE));
    });

    typeDraft("office ");
    fireEvent.click(addButton());

    await waitFor(() => {
      expect(screen.getByText(SUCCESS)).toBeTruthy();
      expect(draftField().value).toBe("");
      expectIdle();
    });
    expect(refresh).toHaveBeenCalledWith({ queryKey: ["show", "show-1"] });
    expect(removeButton("Office")).toBeTruthy();
    expect(screen.queryByText(FAILURE)).toBeNull();
    expect(screen.queryByText(REFRESH_FAILURE)).toBeNull();

    await settle();
    expect(escapedErrors).toEqual([]);
  });
});
