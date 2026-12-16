/**
 * Fetch mutator for the Orval-generated client (`./gen`).
 *
 * Generated functions call `apiFetch<T>(path, init)` and get the success body.
 * Any non-2xx response throws an `ApiError` (TanStack Query expects queryFns to
 * throw), and aborts keep their `AbortError`. Every request is logged, and a
 * 401 is reported to the auth coordinator under the auth generation the
 * request was sent with.
 */
import { authCoordinator } from "@/lib/auth-generation";
import type { AuthGeneration, UnauthorizedHandler } from "@/lib/auth-generation";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL || "";

export function registerLogoutHandler(fn: UnauthorizedHandler) {
  authCoordinator.setUnauthorizedHandler(fn);
}

/** A non-2xx API response. `detail` is FastAPI's error detail, when present. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly body: unknown;

  constructor(status: number, body: unknown) {
    const detail =
      body !== null && typeof body === "object" && "detail" in body
        ? (body as { detail: unknown }).detail
        : undefined;
    super(typeof detail === "string" ? detail : `Request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

/** A success response with its HTTP status, for the few callers that need it. */
export type ApiResponse<T> = { data: T; status: number; headers: Headers };

function logRequest(method: string, url: string): void {
  if (process.env.NODE_ENV !== "production") {
    console.log(`Requesting ${method} ${url}`);
  }
}

/** Log a response; 409 conflicts are expected and logged quietly. */
function logResponse(url: string, response: Response): void {
  if (!response.ok) {
    // 409 is a handled conflict (duplicate quality/variant, revision CAS).
    // console.error would open the Next overlay for a case the UI already
    // surfaces as a toast. Log it; don't treat it as an unexpected failure.
    const isHandledConflict = response.status === 409;
    if (process.env.NODE_ENV !== "production") {
      const line = `Request to ${url} ${isHandledConflict ? "returned" : "failed with status"} ${response.status}`;
      if (isHandledConflict) console.log(line);
      else console.error(line);
    } else if (!isHandledConflict) {
      console.error("API request failed", response.status);
    }
  } else if (process.env.NODE_ENV !== "production") {
    console.log(`Request to ${url} succeeded with status ${response.status}`);
  }
}

/** Report a 401 against the auth generation its request was sent under. */
async function reportAuthResponse(
  url: string,
  response: Response,
  generation: AuthGeneration,
): Promise<void> {
  if (response.status === 401 && !url.endsWith("/auth/cookie/logout")) {
    if (process.env.NODE_ENV !== "production") {
      console.log(`Request to ${url} returned 401 (auth generation ${generation})`);
    }
    // The coordinator decides whether this 401 still speaks for the live
    // session: concurrent 401s collapse into one exit, and a 401 answering a
    // request from a previous session is ignored.
    await authCoordinator.reportUnauthorized(generation);
  }
  if (response.status === 403 && process.env.NODE_ENV !== "production") {
    console.log(`Request to ${url} returned 403; consider opening a bug report.`);
  }
}

/** Keep an abort as-is; wrap any other network failure with the URL. */
function normalizeFetchError(url: string, error: unknown, signal?: AbortSignal | null) {
  // An aborted request is not a failure: TanStack cancels in-flight queries at
  // auth boundaries (and on unmount) via the `signal` it passes to fetch.
  // Rewrapping the AbortError hides the abort from TanStack, which then treats
  // the cancellation as a real error and retries it.
  if (error instanceof Error && (signal?.aborted || error.name === "AbortError")) {
    return error;
  }
  console.error(`Fetch to ${url} failed:`, error);
  return new Error(
    `Fetch to ${url} failed: ${error instanceof Error ? error.message : String(error)}`,
    { cause: error },
  );
}

async function readBody(response: Response): Promise<unknown> {
  if ([204, 205, 304].includes(response.status)) return undefined;
  const text = await response.text();
  if (!text) return undefined;
  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("json")) return text;
  try {
    return JSON.parse(text);
  } catch (error) {
    // A gateway can answer an error with a broken JSON body; keep the status
    // (ApiError) and the raw text. A broken success body is a real failure.
    if (!response.ok) return text;
    throw error;
  }
}

/** Send a request; return the success response or throw `ApiError`. */
export async function apiFetchResponse<T>(
  path: string,
  init: RequestInit,
): Promise<ApiResponse<T>> {
  const url = `${BASE_URL}${path}`;
  logRequest(init.method ?? "GET", url);
  // A 401 may only end the session its request was sent under, so a slow
  // request from a previous session cannot log out the account that replaced it.
  const generation = authCoordinator.current();
  let response: Response;
  try {
    response = await fetch(url, { credentials: "include", ...init });
  } catch (error) {
    throw normalizeFetchError(url, error, init.signal);
  }
  logResponse(url, response);
  await reportAuthResponse(url, response, generation);
  const body = await readBody(response);
  if (!response.ok) throw new ApiError(response.status, body);
  return { data: body as T, status: response.status, headers: response.headers };
}

/** Orval mutator: send a request; return the success body or throw `ApiError`. */
export async function apiFetch<T>(path: string, init: RequestInit): Promise<T> {
  return (await apiFetchResponse<T>(path, init)).data;
}
