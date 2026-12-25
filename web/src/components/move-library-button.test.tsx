// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { toast, Toaster } from "sonner";

import { MoveLibraryButton } from "@/components/move-library-button";

type MediaType = "show" | "movie";

import { stubApiFetch, type ApiCall, type ApiReply, type ApiRoute } from "@/test-utils/api-fetch";

let moveHandler: ApiRoute;

const server = {
  library: "Archive",
  revision: 1,
};

const libraries = [
  { name: "Archive", path: "/archive" },
  { name: "Kids", path: "/kids" },
];

function isExpectedMove(mediaType: MediaType, mediaId: string, call: ApiCall) {
  const segment = mediaType === "show" ? "shows" : "movies";
  return (
    call.method === "POST" &&
    call.path === `/api/v1/${segment}/${mediaId}/move-library` &&
    call.query.get("target_library") === "Kids" &&
    call.query.get("delete_source") === "true"
  );
}

function httpErrorResult(detail: string): ApiReply {
  return { status: 400, body: { detail } };
}

/** Answers a move: errors unless it is the expected request, else runs `onMove`. */
function expectMove(
  mediaType: MediaType,
  mediaId: string,
  onMove: () => ApiReply | Promise<ApiReply>,
): ApiRoute {
  return (call) =>
    isExpectedMove(mediaType, mediaId, call) ? onMove() : httpErrorResult("Bad move request");
}

/** Plays each handler once, in order. */
function inSequence(...handlers: ApiRoute[]): ApiRoute {
  const queue = [...handlers];
  return (call) => {
    const next = queue.shift();
    if (!next) throw new Error("unexpected extra move call");
    return next(call);
  };
}

function renderMove(mediaType: MediaType, mediaId: string) {
  function Harness() {
    const detail = useQuery({
      queryKey: [mediaType, mediaId],
      queryFn: async () => ({
        library: server.library,
        revision: server.revision,
      }),
    });
    if (!detail.data) return <p>Loading detail</p>;
    return (
      <>
        <p>Library {detail.data.library}</p>
        <p>Revision {detail.data.revision}</p>
        <MoveLibraryButton
          mediaId={mediaId}
          mediaType={mediaType}
          currentLibrary={detail.data.library}
        />
      </>
    );
  }

  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <Harness />
      <Toaster />
    </QueryClientProvider>,
  );
}

function moveButton() {
  return screen.getByRole("button", { name: "Move" }) as HTMLButtonElement;
}

function isDisabled(button: HTMLButtonElement) {
  return button.disabled || button.getAttribute("aria-disabled") === "true";
}

function libraryInput() {
  const trigger = screen.getByRole("combobox");
  const input = document.getElementById(`${trigger.id}-hidden-input`);
  if (!(input instanceof HTMLInputElement)) {
    throw new Error("Target library input is missing");
  }
  return input;
}

async function openMoveDialog() {
  fireEvent.click(screen.getByRole("button", { name: "Move files" }));
  await screen.findByRole("dialog");
}

async function chooseLibrary(label: string) {
  const trigger = screen.getByRole("combobox");
  fireEvent.mouseDown(trigger);
  const option = await screen.findByRole("option", { name: label });
  fireEvent.pointerDown(option, { pointerType: "mouse", button: 0 });
  fireEvent.click(option);
  await waitFor(() => {
    expect(libraryInput().value).toBe(label);
  });
}

async function moveToKids() {
  await openMoveDialog();
  await chooseLibrary("Kids");
  await waitFor(() => {
    expect(isDisabled(moveButton())).toBe(false);
  });
  fireEvent.click(moveButton());
}

beforeEach(() => {
  server.library = "Archive";
  server.revision = 1;
  vi.spyOn(console, "error").mockImplementation(() => {});
  moveHandler = () => {
    throw new Error("move handler not set");
  };
  const move: ApiRoute = (call) => moveHandler(call);
  stubApiFetch({
    "GET /api/v1/shows/libraries": () => ({ body: libraries }),
    "GET /api/v1/movies/libraries": () => ({ body: libraries }),
    "POST /api/v1/shows/show-1/move-library": move,
    "POST /api/v1/movies/movie-1/move-library": move,
  });
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("MoveLibraryButton", () => {
  it("closes the show dialog and refreshes the title after a parsed move", async () => {
    moveHandler = expectMove("show", "show-1", () => {
      server.library = "Kids";
      server.revision += 1;
      return { body: { moved: 3, library_changed: true, errors: [] } };
    });

    renderMove("show", "show-1");
    expect(await screen.findByText("Library Archive")).toBeTruthy();
    expect(screen.getByText("Revision 1")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText("Moved 3 file(s)")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Kids")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });

  it("closes the movie dialog and refreshes the title after a parsed move", async () => {
    moveHandler = expectMove("movie", "movie-1", () => {
      server.library = "Kids";
      server.revision += 1;
      return { body: { moved: 4, library_changed: true, errors: [] } };
    });

    renderMove("movie", "movie-1");
    expect(await screen.findByText("Library Archive")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText("Moved 4 file(s)")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Kids")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });

  it("shows the parsed skip reason, closes the dialog, and refreshes the title", async () => {
    moveHandler = expectMove("show", "show-1", () => {
      server.revision += 1;
      return { body: { moved: 0, skipped: true, reason: "already in target library" } };
    });

    renderMove("show", "show-1");
    expect(await screen.findByText("Revision 1")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText("Skipped: already in target library")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Archive")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });

  it("shows the first error of a move that is not complete, and refreshes the title", async () => {
    moveHandler = expectMove("show", "show-1", () => {
      server.revision += 1;
      return { body: { moved: 2, library_changed: false, errors: ["disk full"] } };
    });

    renderMove("show", "show-1");
    expect(await screen.findByText("Revision 1")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText("Move not complete: disk full")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Archive")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });

  it("keeps the dialog retryable after an HTTP error, then refreshes the title on retry", async () => {
    moveHandler = inSequence(
      () => httpErrorResult("No such library"),
      expectMove("show", "show-1", () => {
        server.library = "Kids";
        server.revision += 1;
        return { body: { moved: 1, library_changed: true, errors: [] } };
      }),
    );

    renderMove("show", "show-1");
    expect(await screen.findByText("Library Archive")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText("Move failed: No such library")).toBeTruthy();
      expect(isDisabled(moveButton())).toBe(false);
    });
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByText("Library Archive")).toBeTruthy();
    expect(screen.getByText("Revision 1")).toBeTruthy();

    fireEvent.click(moveButton());

    await waitFor(() => {
      expect(screen.getByText("Moved 1 file(s)")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Kids")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });

  it("keeps the dialog retryable after a rejected transport, then refreshes the title on retry", async () => {
    moveHandler = inSequence(
      () => {
        throw new TypeError("Failed to fetch");
      },
      expectMove("movie", "movie-1", () => {
        server.library = "Kids";
        server.revision += 1;
        return { body: { moved: 5, library_changed: true, errors: [] } };
      }),
    );

    renderMove("movie", "movie-1");
    expect(await screen.findByText("Library Archive")).toBeTruthy();

    await moveToKids();

    await waitFor(() => {
      expect(screen.getByText(/^Move failed: .*Failed to fetch$/)).toBeTruthy();
      expect(isDisabled(moveButton())).toBe(false);
    });
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByText("Revision 1")).toBeTruthy();

    fireEvent.click(moveButton());

    await waitFor(() => {
      expect(screen.getByText("Moved 5 file(s)")).toBeTruthy();
      expect(screen.queryByRole("dialog")).toBeNull();
      expect(screen.getByText("Library Kids")).toBeTruthy();
      expect(screen.getByText("Revision 2")).toBeTruthy();
    });
  });
});
