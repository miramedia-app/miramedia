import { ApiError } from "@/lib/api/fetch";

/** Text for the account error codes that a user can act on. */
const CODE_TEXT: Record<string, string> = {
  LAST_SUPERUSER: "At least one active administrator must stay.",
  UPDATE_USER_INVALID_CURRENT_PASSWORD: "The current password is not correct.",
  SECOND_FACTOR_INVALID_CODE: "The code is not correct, or it was used before.",
  LOGIN_SECOND_FACTOR_INVALID: "The code is not correct, or it was used before.",
  UPDATE_USER_EMAIL_ALREADY_EXISTS: "Another user has this email address.",
};

/** Text for an error that the user can correct. Undefined for each other error. */
export function knownErrorText(error: unknown): string | undefined {
  if (typeof error !== "object" || error === null || !("detail" in error)) return undefined;
  const { detail } = error as { detail: unknown };
  if (typeof detail === "string") return CODE_TEXT[detail];
  // Password rules answer with { code, reason }.
  if (typeof detail === "object" && detail !== null && "reason" in detail) {
    return String(detail.reason);
  }
  return undefined;
}

/** Pull a FastAPI string `detail` out of an error (`ApiError` or `{ detail }`). */
export function apiErrorDetail(error: unknown, fallback: string): string {
  const known = knownErrorText(error);
  if (known !== undefined) return known;
  if (typeof error === "object" && error !== null && "detail" in error) {
    const { detail } = error as { detail: unknown };
    if (typeof detail === "string" && detail.trim()) return detail;
  }
  return fallback;
}

/** The first problem of a 422 answer, with the name of the field. */
export function validationErrorText(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || !Array.isArray(error.detail)) return undefined;
  const [first] = error.detail as { loc?: unknown[]; msg?: string }[];
  if (!first?.msg) return undefined;
  const field = (first.loc ?? []).filter((part) => part !== "body").join(".");
  const reason = first.msg.replace(/^Value error, /, "");
  return field ? `${field}: ${reason}` : reason;
}

/** The server's reason for a 409, such as files in use by an encode. Undefined for other errors. */
export function conflictReason(error: unknown): string | undefined {
  if (!(error instanceof ApiError) || error.status !== 409) return undefined;
  return apiErrorDetail(error, "") || undefined;
}
