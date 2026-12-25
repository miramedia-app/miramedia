// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { stubApiFetch } from "@/test-utils/api-fetch";
import { StatusFeedsPanel } from "./feeds-panel";

let search = new URLSearchParams();
vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/system/status",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => search,
}));
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));

const ITEM = "33333333-3333-4333-8333-333333333333";
const MOVIE = "11111111-1111-4111-8111-111111111111";

function item(values: object) {
  return {
    id: ITEM,
    source_id: "s1",
    title: "Night.Film.1968.1080p",
    size: 1024 ** 3,
    indexer: "tracker",
    usenet: false,
    seeders: 4,
    age: 0,
    media_type: "movie",
    media_id: MOVIE,
    media_name: "Night Film",
    decision: "would_grab",
    score: 310,
    first_seen_at: "2026-12-20T10:00:00Z",
    ...values,
  };
}

beforeEach(() => {
  Object.assign(globalThis, { BASE_UI_ANIMATIONS_DISABLED: true });
  search = new URLSearchParams("tab=feeds&f=decision%3Awould_grab&q=night");
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("filters on the server, shows a failing feed, and explains a release", async () => {
  const api = stubApiFetch();
  api.routes["GET /api/v1/feeds"] = () => ({
    body: {
      enabled: true,
      start_downloads: true,
      poll_interval_minutes: 15,
      sources: [
        {
          id: "s1",
          backend: "native",
          indexer_key: "k",
          name: "yts",
          enabled: true,
          consecutive_failures: 2,
          last_error: "HTTP 503",
          last_success_at: null,
          next_poll_at: null,
        },
      ],
      decisions: { would_grab: 1, unmatched: 4 },
      accuracy: { matched_titles: 1, downloaded_titles: 1, average_lead_minutes: 30 },
    },
  });
  api.routes["GET /api/v1/feeds/items"] = () => ({
    body: { items: [item({})], total: 1, offset: 0, limit: 50 },
  });
  api.routes[`GET /api/v1/feeds/items/${ITEM}/explanation`] = () => ({
    status: 404,
    body: { detail: "This feed item has no matched title" },
  });

  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <StatusFeedsPanel enabled />
    </QueryClientProvider>,
  );

  expect(await screen.findByText(/A match starts the automatic search/)).toBeTruthy();
  expect(screen.getByText(/HTTP 503, 2 in a row/)).toBeTruthy();
  expect(screen.getByText("30 minutes after the match on average")).toBeTruthy();
  const link = await screen.findByRole("link", { name: "Night Film" });
  expect(link.getAttribute("href")).toBe(`/dashboard/movies/${MOVIE}`);
  const { query } = api.callsTo("GET /api/v1/feeds/items")[0]!;
  expect(query.get("decision")).toBe("would_grab");
  expect(query.get("q")).toBe("night");

  fireEvent.click(screen.getByRole("button", { name: "Explain Night.Film.1968.1080p" }));
  expect(await screen.findByText("Error 404. This feed item has no matched title")).toBeTruthy();
});
