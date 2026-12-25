// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { toast, Toaster } from "sonner";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

vi.mock("next/navigation", () => ({
  useParams: () => ({ movieId: "movie-1" }),
  usePathname: () => "/dashboard/movies/movie-1",
}));
vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({ user: { id: "user-1", is_superuser: true } }),
}));
vi.mock("@/components/providers/features-provider", () => ({ useFeatures: () => ({}) }));
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }));
vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));
vi.mock("@/components/media-detail-hero", () => ({ MediaDetailHero: () => null }));

import MovieDetailClientPage from "./client-page";

const BUSY = "These files are in use. Try again later.";
const FILES = ["a", "b", "c"].map((id) => ({
  id,
  movie_id: "movie-1",
  file_name: `${id}.mkv`,
  quality: 2,
  file_path_suffix: "",
  file_status: "imported",
}));

let api: ReturnType<typeof stubApiFetch>;

/** Answers the delete of each file after a short wait and records the overlap. */
function serveDeletes(replyFor: (id: string) => ApiReply) {
  const seen = { inFlight: 0, peak: 0 };
  for (const { id } of FILES) {
    api.routes[`DELETE /api/v1/movies/movie-1/files/${id}`] = async () => {
      seen.inFlight += 1;
      seen.peak = Math.max(seen.peak, seen.inFlight);
      await new Promise((resolve) => setTimeout(resolve, 5));
      seen.inFlight -= 1;
      return replyFor(id);
    };
  }
  return seen;
}

const deletes = () => api.calls.filter((call) => call.method === "DELETE");

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <MovieDetailClientPage />
      <Toaster />
    </QueryClientProvider>,
  );
}

async function deleteAllFiles() {
  renderPage();
  fireEvent.click(await screen.findByText("Select all files"));
  await screen.findByText("3 files selected");
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  const dialog = await screen.findByRole("alertdialog");
  fireEvent.change(within(dialog).getByPlaceholderText("delete"), { target: { value: "delete" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
}

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
  api = stubApiFetch({
    "GET /api/v1/movies/movie-1/detail-bundle": () => ({
      body: {
        movie: { id: "movie-1", name: "The General", year: 1926, torrents: [] },
        files: FILES,
        subtitles: [],
      },
    }),
    "GET /api/v1/movies/movie-1/torrents": () => ({ body: [] }),
  });
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("bulk delete of the files of one movie", () => {
  it("never has two deletes in flight, because they need the same movie lock", async () => {
    const seen = serveDeletes(() => ({ status: 204 }));
    await deleteAllFiles();

    expect(await screen.findByText("3 files deleted")).toBeTruthy();
    expect(deletes()).toHaveLength(3);
    expect(seen.peak).toBe(1);
  });

  it("shows why the server refused some files", async () => {
    serveDeletes((id) => (id === "b" ? { status: 409, body: { detail: BUSY } } : { status: 204 }));
    await deleteAllFiles();

    expect(await screen.findByText("2 deleted, 1 failed")).toBeTruthy();
    expect(screen.getByText(BUSY)).toBeTruthy();
    await waitFor(() => expect(screen.getByText("1 file selected")).toBeTruthy());
  });
});

describe("the torrents of one movie", () => {
  const TORRENTS = [
    { id: "t1", title: "Loading release", status: 2, quality: 2, progress: 10 },
    { id: "t2", title: "Paused release", status: 3, quality: 2, progress: 20 },
  ];

  beforeEach(() => {
    api.routes["GET /api/v1/movies/movie-1/detail-bundle"] = () => ({
      body: {
        movie: { id: "movie-1", name: "The General", year: 1926, torrents: TORRENTS },
        files: [],
        subtitles: [],
      },
    });
    api.routes["GET /api/v1/movies/movie-1/torrents"] = () => ({ body: TORRENTS });
  });

  it("pauses only the selected torrents that load", async () => {
    api.routes["POST /api/v1/torrents/t1/pause"] = () => ({ body: TORRENTS[0] });
    renderPage();
    fireEvent.click(await screen.findByText("Select all torrents"));
    await screen.findByText("2 torrents selected");
    // The first button is in the bar, the second one is in the row.
    fireEvent.click(screen.getAllByRole("button", { name: "Pause" })[0]!);

    expect(await screen.findByText("1 torrent paused")).toBeTruthy();
  });

  it("keeps the dialog open when the server refuses the deletion", async () => {
    api.routes["DELETE /api/v1/torrents/t1"] = () => ({ status: 500 });
    renderPage();
    await screen.findByText("Loading release");
    fireEvent.click(screen.getAllByRole("button", { name: "More actions" })[0]!);
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Delete torrent?")).toBeTruthy();
    fireEvent.change(within(dialog).getByPlaceholderText("delete"), {
      target: { value: "delete" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));

    expect(await screen.findByText("Failed to delete torrent")).toBeTruthy();
    expect(screen.getByRole("alertdialog")).toBeTruthy();
  });
});
