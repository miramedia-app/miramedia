import { ApiError } from "@/lib/api/fetch";

/** Pull a FastAPI string `detail` out of an error (`ApiError` or `{ detail }`). */
export function apiErrorDetail(error: unknown, fallback: string): string {
  if (typeof error === "object" && error !== null && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
  }
  return fallback;
}

/** The server's reason for a 409, such as files in use by an encode. Undefined for other errors. */
export function conflictReason(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return undefined;
  return apiErrorDetail(error, "") || undefined;
}
