// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { toast, Toaster } from "sonner";
import type { PublicMovie, PublicShow } from "@/lib/api/gen/models";
import { stubApiFetch, type ApiReply } from "@/test-utils/api-fetch";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/components/providers/user-provider", () => ({
  useUser: () => ({ user: { id: "user-1", is_superuser: true } }),
}));
vi.mock("@/components/providers/features-provider", () => ({ useFeatures: () => ({}) }));

import { MediaActionsMenu } from "./media-actions-menu";

const BUSY = "These files are in use. Try again later.";
const media = { id: "title-1", name: "The General", year: 1926 };

async function deleteTitle(mediaType: "show" | "movie", reply: ApiReply) {
  stubApiFetch({ [`DELETE /api/v1/${mediaType}s/title-1`]: () => reply });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MediaActionsMenu
        media={media as unknown as PublicMovie | PublicShow}
        mediaType={mediaType}
      />
      <Toaster />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "Delete" }));
  const dialog = await screen.findByRole("alertdialog");
  fireEvent.change(within(dialog).getByPlaceholderText("delete"), { target: { value: "delete" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Delete" }));
}

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  vi.spyOn(console, "log").mockImplementation(() => {});
});

afterEach(() => {
  toast.dismiss();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe.each(["show", "movie"] as const)("delete of a %s", (mediaType) => {
  it("shows the server reason when the title is busy", async () => {
    await deleteTitle(mediaType, { status: 409, body: { detail: BUSY } });
    expect(await screen.findByText(BUSY)).toBeTruthy();
  });

  it("shows the general text for another error", async () => {
    await deleteTitle(mediaType, { status: 500, body: { detail: "internal text" } });
    expect(await screen.findByText(`Failed to delete ${mediaType}`)).toBeTruthy();
    expect(screen.queryByText("internal text")).toBeNull();
  });
});
