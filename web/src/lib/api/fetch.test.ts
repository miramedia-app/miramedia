import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiFetch, apiFetchResponse } from "@/lib/api/fetch";
import { authCoordinator } from "@/lib/auth-generation";

function stubFetch(impl: (url: string, init: RequestInit) => Promise<Response>) {
  const fn = vi.fn(impl);
  vi.stubGlobal("fetch", fn);
  return fn;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("apiFetch", () => {
  it("sends cookies and returns the parsed body", async () => {
    const fetchFn = stubFetch(async () => json(200, [{ id: "1" }]));

    await expect(apiFetch("/api/v1/watchlists", { method: "GET" })).resolves.toEqual([{ id: "1" }]);
    expect(fetchFn).toHaveBeenCalledWith("/api/v1/watchlists", {
      credentials: "include",
      method: "GET",
    });
  });

  it("returns undefined for an empty 204", async () => {
    stubFetch(async () => new Response(null, { status: 204 }));
    await expect(apiFetch("/api/v1/x", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("throws ApiError with status and FastAPI detail on non-2xx", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch(async () => json(409, { detail: "Already exists" }));

    const error = await apiFetch("/api/v1/x", { method: "POST" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 409,
      detail: "Already exists",
      message: "Already exists",
    });
  });

  it("keeps the status when an error response has a broken JSON body", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch(
      async () =>
        new Response("<html>Bad gateway", {
          status: 502,
          headers: { "content-type": "application/json" },
        }),
    );

    const error = await apiFetch("/api/v1/x", {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 502, body: "<html>Bad gateway" });
  });

  it("reports a 401 under the generation the request was sent with", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const report = vi.spyOn(authCoordinator, "reportUnauthorized").mockResolvedValue();
    const sentUnder = authCoordinator.current();
    stubFetch(async () => json(401, { detail: "Unauthorized" }));

    await expect(apiFetch("/api/v1/watchlists", { method: "GET" })).rejects.toMatchObject({
      status: 401,
    });
    expect(report).toHaveBeenCalledWith(sentUnder);
  });

  it("does not report the 401 of the logout call itself", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const report = vi.spyOn(authCoordinator, "reportUnauthorized").mockResolvedValue();
    stubFetch(async () => json(401, { detail: "Unauthorized" }));

    await expect(apiFetch("/api/v1/auth/cookie/logout", { method: "POST" })).rejects.toBeInstanceOf(
      ApiError,
    );
    expect(report).not.toHaveBeenCalled();
  });

  it("passes an abort through untouched, so TanStack does not retry it", async () => {
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => {});
    const abort = new DOMException("signal is aborted without reason", "AbortError");
    const controller = new AbortController();
    controller.abort();
    stubFetch(async () => {
      throw abort;
    });

    await expect(apiFetch("/api/v1/x", { signal: controller.signal })).rejects.toBe(abort);
    expect(errorLog).not.toHaveBeenCalled();
  });

  it("passes an AbortError through even when the signal is not aborted", async () => {
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => {});
    const abort = new DOMException("signal is aborted without reason", "AbortError");
    stubFetch(async () => {
      throw abort;
    });

    await expect(apiFetch("/api/v1/x", {})).rejects.toBe(abort);
    expect(errorLog).not.toHaveBeenCalled();
  });

  it("wraps a network failure with the URL", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const cause = new TypeError("Failed to fetch");
    stubFetch(async () => {
      throw cause;
    });

    const error = await apiFetch("/api/v1/x", {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toBe("Fetch to /api/v1/x failed: Failed to fetch");
    expect((error as Error).cause).toBe(cause);
  });
});

describe("response logging", () => {
  it("does not console.error a 409 conflict the UI is expected to handle", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    const logSpy = vi.spyOn(console, "log").mockImplementation(() => {});
    stubFetch(async () => json(409, { detail: "Duplicate" }));

    await expect(apiFetch("/api/v1/x", { method: "POST" })).rejects.toMatchObject({ status: 409 });
    expect(errorSpy).not.toHaveBeenCalled();
    expect(logSpy).toHaveBeenCalledWith("Request to /api/v1/x returned 409");
  });

  it("console.errors an unexpected 5xx failure once", async () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    stubFetch(async () => json(500, { detail: "boom" }));

    await expect(apiFetch("/api/v1/x", {})).rejects.toMatchObject({ status: 500 });
    expect(errorSpy).toHaveBeenCalledOnce();
  });
});

describe("apiFetchResponse", () => {
  it("returns the success status with the body", async () => {
    stubFetch(async () => json(201, { id: "a" }));
    await expect(apiFetchResponse("/api/v1/x", { method: "POST" })).resolves.toMatchObject({
      data: { id: "a" },
      status: 201,
    });
  });
});
