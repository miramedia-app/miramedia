import { confirmAction } from "@/components/confirm-dialog";
import { ApiError } from "@/lib/api/fetch";

/** The server refused a release name that looks like an executable file. */
export function isFlaggedTitleError(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 422) return false;
  const body = error.body as { code?: unknown } | null;
  return body?.code === "executable_title_flagged";
}

export function confirmFlaggedTitle(): Promise<boolean> {
  return confirmAction({
    title: "Download this release?",
    description:
      "The release name looks like an executable file, and not like a video. The checks of its files still apply.",
    confirmLabel: "Download anyway",
    destructive: true,
  });
}
