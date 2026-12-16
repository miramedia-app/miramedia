// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { stubApiFetch } from "@/test-utils/api-fetch";

const mocks = vi.hoisted(() => ({
  toastSuccess: vi.fn(),
  toastError: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    success: (...args: unknown[]) => mocks.toastSuccess(...args),
    error: (...args: unknown[]) => mocks.toastError(...args),
  },
}));

vi.mock("@/hooks/use-bulk-torrent-actions", () => ({
  useBulkTorrentActions: () => ({
    bulkWorking: false,
    pause: vi.fn(),
    resume: vi.fn(),
    remove: vi.fn(),
    pauseOne: vi.fn(),
    resumeOne: vi.fn(),
    retryOne: vi.fn(),
  }),
}));

vi.mock("@/lib/api/media-queries", () => ({
  showDetailBundleQueryOptions: (showId: string) => ({
    queryKey: ["show", showId, "bundle"],
    queryFn: async () => ({
      show: {
        id: showId,
        name: "Test Show",
        overview: "",
        year: 2020,
        external_id: "ext",
        metadata_provider: "native",
        seasons: [
          {
            id: "season-a",
            number: 1,
            skipped: false,
            episodes: [
              {
                id: "episode-a1",
                number: 1,
                title: "Pilot",
                skipped: false,
              },
            ],
          },
          {
            id: "season-b",
            number: 2,
            skipped: false,
            episodes: [
              {
                id: "episode-b1",
                number: 1,
                title: "Second",
                skipped: false,
              },
            ],
          },
        ],
      },
      torrents: [],
      subtitles_by_episode: {},
    }),
  }),
}));

import { useShowDetail } from "@/hooks/use-show-detail";

function createClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
}

function wrapperFor(qc: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

describe("useShowDetail season files", () => {
  let api: ReturnType<typeof stubApiFetch>;

  beforeEach(() => {
    api = stubApiFetch({
      "GET /api/v1/shows/show-1/torrents": () => ({ body: [] }),
      "POST /api/v1/seasons/files/batch": () => ({
        body: {
          results: {
            "season-a": [
              { id: "file-a", episode_id: "episode-a1", quality: "fullhd", torrent_id: null },
            ],
            "season-b": [
              { id: "file-b", episode_id: "episode-b1", quality: "fullhd", torrent_id: null },
            ],
          },
          errors: {},
        },
      }),
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("fetches expanded season files in one batch request and seeds per-season cache", async () => {
    const qc = createClient();
    const { result } = renderHook(() => useShowDetail("show-1"), {
      wrapper: wrapperFor(qc),
    });

    await waitFor(() => expect(result.current.show).toBeDefined());

    await act(async () => {
      result.current.toggleSeason("season-a");
      result.current.toggleSeason("season-b");
    });

    await waitFor(() => {
      expect(api.callsTo("POST /api/v1/seasons/files/batch")).toHaveLength(1);
    });

    expect(api.callsTo("POST /api/v1/seasons/files/batch")[0]).toMatchObject({
      signal: expect.any(AbortSignal),
      body: {
        season_ids: ["season-a", "season-b"],
        show_id: "show-1",
      },
    });
    expect(api.calls.some((c) => /^\/api\/v1\/seasons\/[^/]+\/files$/.test(c.path))).toBe(false);

    await waitFor(() => {
      expect(qc.getQueryData(["season-files", "season-a"])).toBeDefined();
      expect(qc.getQueryData(["season-files", "season-b"])).toBeDefined();
    });
  });
});

describe("useShowDetail confirmDelete", () => {
  let api: ReturnType<typeof stubApiFetch>;

  beforeEach(() => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    api = stubApiFetch({
      "GET /api/v1/shows/show-1/torrents": () => ({ body: [] }),
      "POST /api/v1/seasons/files/batch": () => ({ body: { results: {}, errors: {} } }),
      "DELETE /api/v1/episodes/files/file-a": () => ({
        status: 404,
        body: { detail: "Episode file not found." },
      }),
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("treats a 404 on file delete as already-gone success", async () => {
    const qc = createClient();
    const { result } = renderHook(() => useShowDetail("show-1"), {
      wrapper: wrapperFor(qc),
    });

    await waitFor(() => expect(result.current.show).toBeDefined());

    act(() => {
      result.current.openDeleteModal({ type: "file", fileId: "file-a" });
      result.current.setDeleteConfirmText("delete");
    });

    await act(async () => {
      await result.current.confirmDelete();
    });

    const deletes = api.callsTo("DELETE /api/v1/episodes/files/file-a");
    expect(deletes).toHaveLength(1);
    expect(deletes[0]!.query.get("delete_from_disk")).toBe("true");
    expect(deletes[0]!.query.get("block_source")).toBe("false");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("File deleted");
    expect(mocks.toastError).not.toHaveBeenCalled();
    expect(result.current.deleteTarget).toBeNull();
  });
});
