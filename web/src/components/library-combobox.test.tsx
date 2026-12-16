// @vitest-environment jsdom
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { LibraryCombobox } from "@/components/library-combobox";
import type { PublicShow } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply, type ApiRoute } from "@/test-utils/api-fetch";

const mocks = vi.hoisted(() => ({
  toastError: vi.fn(),
  toastSuccess: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: {
    error: (...args: unknown[]) => mocks.toastError(...args),
    success: (...args: unknown[]) => mocks.toastSuccess(...args),
  },
}));

type Show = PublicShow;
type PostCall = { path: string; library: string | null };

const REJECTED: ApiReply = { status: 422, body: { detail: "Rejected" } };
const SAVED: ApiReply = { status: 204 };

/** Current handler for every library POST; tests swap it per scenario. */
let postHandler: ApiRoute;
let api: ReturnType<typeof stubApiFetch>;

function installDomShims() {
  const proto = HTMLElement.prototype;
  if (!proto.hasPointerCapture) proto.hasPointerCapture = () => false;
  if (!proto.setPointerCapture) proto.setPointerCapture = () => {};
  if (!proto.releasePointerCapture) proto.releasePointerCapture = () => {};
  if (!proto.scrollIntoView) proto.scrollIntoView = () => {};
  if (!("ResizeObserver" in globalThis)) {
    class ResizeObserverShim {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", ResizeObserverShim);
  }
}

installDomShims();

function show(overrides: { id?: string; library?: string | null } = {}): Show {
  return {
    id: overrides.id ?? "show-1",
    name: "Show",
    library: overrides.library === undefined ? "TV" : overrides.library,
  } as Show;
}

function libraries() {
  return [
    { name: "Default", path: "/default" },
    { name: "TV", path: "/tv" },
    { name: "Movies", path: "/movies" },
    { name: "Archive", path: "/archive" },
  ];
}

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

let qc: QueryClient;

function Wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

function postCalls(): PostCall[] {
  return api.calls
    .filter((call) => call.method === "POST")
    .map((call) => ({ path: call.path, library: call.query.get("library") }));
}

function nextPosts(...replies: (ApiReply | Promise<ApiReply> | Error)[]): ApiRoute {
  const queue = [...replies];
  return () => {
    const next = queue.shift() ?? SAVED;
    if (next instanceof Error) throw next;
    return next;
  };
}

function libraryButton() {
  const button = screen.getAllByRole("combobox").find((node) => node.tagName === "BUTTON");
  if (!button) throw new Error("missing library button");
  return button;
}

function shownLibrary() {
  return (libraryButton().textContent ?? "").replace(/\s+/g, " ").trim();
}

async function pickLibrary(name: string) {
  fireEvent.click(libraryButton());
  const option = await screen.findByRole("option", { name });
  fireEvent.click(option);
}

describe("LibraryCombobox", () => {
  beforeEach(() => {
    qc = createClient();
    mocks.toastError.mockReset();
    mocks.toastSuccess.mockReset();
    vi.spyOn(console, "error").mockImplementation(() => {});
    postHandler = () => SAVED;
    const post: ApiRoute = (call) => postHandler(call);
    api = stubApiFetch({
      "GET /api/v1/shows/libraries": () => ({ body: libraries() }),
      "GET /api/v1/movies/libraries": () => ({ body: libraries() }),
      "POST /api/v1/shows/show-1/library": post,
      "POST /api/v1/shows/show-a/library": post,
      "POST /api/v1/movies/movie-1/library": post,
    });
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    // No unstubAllGlobals: the module-level ResizeObserver shim must survive.
    vi.restoreAllMocks();
  });

  it("follows a refreshed library when no save is in progress", () => {
    const view = render(
      <Wrapper>
        <LibraryCombobox media={show({ library: "" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Default");

    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "Movies" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Movies");
  });

  it("restores the saved library after an HTTP error and a transport error", async () => {
    postHandler = nextPosts(REJECTED);
    const view = render(
      <Wrapper>
        <LibraryCombobox media={show()} mediaType="show" />
      </Wrapper>,
    );

    await act(async () => {
      await pickLibrary("Movies");
    });
    await settle();
    expect(shownLibrary()).toBe("TV");
    expect(mocks.toastError).toHaveBeenCalledWith("Rejected");
    expect(postCalls()[0]).toEqual({ path: "/api/v1/shows/show-1/library", library: "Movies" });

    postHandler = nextPosts(new Error("network"));
    await act(async () => {
      await pickLibrary("Archive");
    });
    await settle();
    expect(shownLibrary()).toBe("TV");
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to update library");
    expect(mocks.toastSuccess).not.toHaveBeenCalled();

    postHandler = () => SAVED;
    await act(async () => {
      await pickLibrary("Movies");
    });
    await settle();
    expect(shownLibrary()).toBe("Movies");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Library updated to Movies");

    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "Movies" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Movies");
  });

  it("posts a movie library change to the movie endpoint", async () => {
    render(
      <Wrapper>
        <LibraryCombobox media={show({ id: "movie-1", library: "Default" })} mediaType="movie" />
      </Wrapper>,
    );

    await act(async () => {
      await pickLibrary("Archive");
    });
    await settle();

    expect(shownLibrary()).toBe("Archive");
    expect(postCalls()[0]).toEqual({ path: "/api/v1/movies/movie-1/library", library: "Archive" });
  });

  it("serializes library changes and keeps the latest choice", async () => {
    const first = deferred<ApiReply>();
    const second = deferred<ApiReply>();
    postHandler = nextPosts(first.promise, second.promise);
    render(
      <Wrapper>
        <LibraryCombobox media={show()} mediaType="show" />
      </Wrapper>,
    );

    await act(async () => {
      await pickLibrary("Movies");
    });
    expect(shownLibrary()).toBe("Movies");
    expect(postCalls()).toHaveLength(1);

    await act(async () => {
      await pickLibrary("Archive");
    });
    expect(shownLibrary()).toBe("Archive");
    expect(postCalls()).toHaveLength(1);

    await act(async () => {
      first.resolve(REJECTED);
    });
    await settle();
    expect(shownLibrary()).toBe("Archive");
    expect(postCalls()).toHaveLength(2);
    expect(postCalls()[1]?.library).toBe("Archive");
    expect(mocks.toastError).not.toHaveBeenCalled();

    await act(async () => {
      second.resolve(SAVED);
    });
    await settle();
    expect(shownLibrary()).toBe("Archive");
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Library updated to Archive");
  });

  it("ignores a late library response after the title changes", async () => {
    const pending = deferred<ApiReply>();
    postHandler = nextPosts(pending.promise);
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const view = render(
      <Wrapper>
        <LibraryCombobox media={show({ id: "show-a", library: "TV" })} mediaType="show" />
      </Wrapper>,
    );

    await act(async () => {
      await pickLibrary("Movies");
    });
    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ id: "show-b", library: "Archive" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Archive");

    await act(async () => {
      pending.resolve(SAVED);
    });
    await settle();

    expect(shownLibrary()).toBe("Archive");
    expect(postCalls()[0]?.path).toBe("/api/v1/shows/show-a/library");
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["show", "show-a"] });
    expect(invalidate).not.toHaveBeenCalledWith({ queryKey: ["show", "show-b"] });
  });

  it("keeps a newer library choice while an older refetch arrives", async () => {
    const first = deferred<ApiReply>();
    const second = deferred<ApiReply>();
    postHandler = nextPosts(first.promise, second.promise);
    const view = render(
      <Wrapper>
        <LibraryCombobox media={show({ library: "TV" })} mediaType="show" />
      </Wrapper>,
    );

    await act(async () => {
      await pickLibrary("Movies");
    });
    await act(async () => {
      first.resolve(SAVED);
    });
    await settle();
    expect(shownLibrary()).toBe("Movies");

    await act(async () => {
      await pickLibrary("Archive");
    });
    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "Movies" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Archive");

    await act(async () => {
      second.resolve(SAVED);
    });
    await settle();
    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "Movies" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Archive");

    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "Archive" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("Archive");

    view.rerender(
      <Wrapper>
        <LibraryCombobox media={show({ library: "TV" })} mediaType="show" />
      </Wrapper>,
    );
    expect(shownLibrary()).toBe("TV");
  });
});
