import { vi } from "vitest";

/**
 * Test double for the network under the generated API client (`@/lib/api/gen`).
 * Generated functions call `fetch` through `apiFetch`, so tests stub `fetch`
 * and keep the real client: status handling, `ApiError` and abort behavior
 * stay under test.
 *
 * Routes are keyed `"METHOD /path"` (no query string). A handler returns a
 * reply, or throws to simulate a transport failure. Replace a route during a
 * test by assigning to `api.routes[key]`.
 */
export type ApiCall = {
  method: string;
  path: string;
  query: URLSearchParams;
  body: unknown;
  signal?: AbortSignal | null;
};

export type ApiReply = { status?: number; body?: unknown; headers?: Record<string, string> };

export type ApiRoute = (call: ApiCall) => ApiReply | Response | Promise<ApiReply | Response>;

export function apiReply({ status = 200, body, headers = {} }: ApiReply = {}): Response {
  const empty = body === undefined || status === 204;
  return new Response(empty ? null : JSON.stringify(body), {
    status,
    headers: empty ? headers : { "content-type": "application/json", ...headers },
  });
}

export function stubApiFetch(routes: Record<string, ApiRoute> = {}) {
  const calls: ApiCall[] = [];
  const fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://api.test");
    const method = init.method ?? "GET";
    const call: ApiCall = {
      method,
      path: url.pathname,
      query: url.searchParams,
      body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
      signal: init.signal,
    };
    calls.push(call);
    const route = routes[`${method} ${url.pathname}`];
    if (!route) throw new Error(`unexpected fetch ${method} ${url.pathname}`);
    const result = await route(call);
    return result instanceof Response ? result : apiReply(result);
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    routes,
    calls,
    fetchMock,
    /** Calls to one route, in order. */
    callsTo: (key: string) => calls.filter((c) => `${c.method} ${c.path}` === key),
  };
}
