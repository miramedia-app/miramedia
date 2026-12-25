// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { stubApiFetch } from "@/test-utils/api-fetch";
import UpcomingPage from "./page";

vi.mock("@/components/providers/features-provider", () => ({
  useFeatures: () => ({
    upcoming: true,
    upcoming_default_past_days: 0,
    upcoming_default_future_days: 30,
  }),
  useFeaturesStatus: () => ({ isPending: false, isError: false }),
}));
vi.mock("@/components/watchlists/watchlists-nav", () => ({
  WatchlistsPageShell: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
}));
vi.mock("@/components/watchlists/upcoming-controls", async (original) => ({
  ...(await original<object>()),
  UpcomingControls: () => null,
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const film = (id: string, title: string, date: string) => ({
  media_type: "movie",
  id,
  title,
  date,
  air_time: null,
  poster_id: id,
  downloaded: false,
});

it("continues from the next day and keeps the first page", async () => {
  const api = stubApiFetch();
  api.routes["GET /api/v1/watchlists/upcoming"] = ({ query }) => ({
    body:
      query.get("start") === "2027-01-05"
        ? { items: [film("b", "Second Film", "2027-01-05")], next_start: null }
        : { items: [film("a", "First Film", "2027-01-01")], next_start: "2027-01-05" },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UpcomingPage />
    </QueryClientProvider>,
  );

  fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
  expect(await screen.findByText("Second Film")).toBeTruthy();
  expect(screen.getByText("First Film")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
});
