// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ConfirmHost } from "@/components/confirm-dialog";
import type { PublicShow } from "@/lib/api/gen/models";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { SearchTorrentButton } from "./download-media-dialog";

vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

const show = { id: "show", name: "Example" } as PublicShow;
const preview = "POST /api/v1/torrents/acquisition-recovery/preview";
const review = "POST /api/v1/torrents/acquisition-recovery/review-title";
const download = "POST /api/v1/torrents/download";
const pack = {
  id: "first",
  group_id: "pack",
  title: "Example S01-S02",
  season: [1, 2],
  episode: [],
  size: 1024,
  quality: 2,
  score: 100,
};

beforeEach(() => {
  Object.assign(globalThis, { BASE_UI_ANIMATIONS_DISABLED: true });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function searchShow(episodeNumber?: number) {
  const api = stubApiFetch({
    "GET /api/v1/system/settings": () => ({ body: {} }),
    "POST /api/v1/torrents/acquisition-explanations": () => ({
      body: { raw_count: 0, candidates: [] },
    }),
    [preview]: () => ({ body: { action: "check_client", reason: "Check the pack." } }),
  });
  let send: (event: MessageEvent) => void;
  vi.stubGlobal(
    "EventSource",
    class extends EventTarget {
      constructor() {
        super();
        send = this.dispatchEvent.bind(this);
      }
      close() {}
    },
  );
  function live(id: string) {
    const data = JSON.stringify({ results: [{ ...pack, id }] });
    act(() => {
      send(new MessageEvent("results", { data }));
    });
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SearchTorrentButton show={show} seasonNumber={2} episodeNumber={episodeNumber} />
      <ConfirmHost />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
  live(pack.id);
  return { api, live };
}

it("keeps a pack recovery limited to the episode that opened Search", async () => {
  const { api } = await searchShow(3);
  fireEvent.click(screen.getByRole("button", { name: /Explain the score/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Preview recovery" }));
  await screen.findByText("Check the pack.");
  expect(api.callsTo(preview)[0].body).toEqual({
    context: "show",
    media_id: show.id,
    season_number: 2,
    episode_number: 3,
    indexer_result_id: pack.id,
  });
});

it("keeps the searched season when a pack spans seasons and the input changes", async () => {
  const { api } = await searchShow();
  fireEvent.change(screen.getByLabelText("Season"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: /Explain the score/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Preview recovery" }));
  await screen.findByText("Check the pack.");
  expect(api.callsTo(preview)[0].body).toMatchObject({ season_number: 2, episode_number: null });
});

it("closes the prior report when another result wins its group", async () => {
  const { live } = await searchShow();
  fireEvent.click(screen.getByRole("button", { name: /Explain the score/ }));
  await screen.findByRole("button", { name: "Run again" });
  live("replacement");
  expect(screen.queryByRole("dialog", { name: "Diagnose" })).toBeNull();
});

it("discards a late title review after Search closes", async () => {
  const { api } = await searchShow();
  const response = Promise.withResolvers<{ body: { review_id: string } }>();
  api.routes[download] = () => ({ status: 422, body: { code: "executable_title_flagged" } });
  api.routes[review] = () => response.promise;
  fireEvent.click(screen.getByRole("button", { name: "Download" }));
  await waitFor(() => expect(api.callsTo(review)).toHaveLength(1));
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await act(async () => response.resolve({ body: { review_id: "old" } }));
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(api.callsTo(download)).toHaveLength(1);
});
