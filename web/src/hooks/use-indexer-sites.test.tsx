// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import { stubApiFetch, type ApiRoute } from "@/test-utils/api-fetch";
import type { Site } from "@/lib/indexers";
import type { NewSiteForm } from "@/hooks/use-indexer-sites";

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

import { useIndexerSites } from "@/hooks/use-indexer-sites";

const TRANSPORT_ERROR = new Error(
  "Fetch to https://leak.example/private?token=secret failed: network down",
);

const stagedAdd: NewSiteForm = {
  name: "Demo Indexer",
  url: "https://indexer.example/api",
  api_key: "test-key",
  supports_tv: true,
  supports_movies: false,
  cloudflare_protected: true,
  enabled: true,
};

const emptyAdd: NewSiteForm = {
  name: "",
  url: "",
  api_key: "",
  supports_tv: true,
  supports_movies: true,
  cloudflare_protected: false,
  enabled: true,
};

const existingSite: Site = {
  id: "site-1",
  name: "Demo Indexer",
  url: "https://indexer.example/api",
  available_urls: ["https://indexer.example/api", "https://mirror.example/api"],
  mirrors: [
    { url: "https://indexer.example/api", enabled: true, source: "seeded" },
    { url: "https://mirror.example/api", enabled: false, source: "user" },
  ],
  api_key: "test-key",
  supports_tv: true,
  supports_movies: false,
  cloudflare_protected: true,
  site_type: "torznab",
  enabled: true,
  priority: 25,
};

const stagedMirrors = [
  { url: "https://indexer.example/api", enabled: true, source: "seeded" as const },
  { url: "https://mirror.example/api", enabled: true, source: "user" as const },
];

function createClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

function wrapperFor(qc: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

async function mountSites() {
  const qc = createClient();
  const rendered = renderHook(() => useIndexerSites(), { wrapper: wrapperFor(qc) });
  await waitFor(() => expect(rendered.result.current.sitesQuery.isSuccess).toBe(true));
  return rendered;
}

const LIST = "GET /api/v1/indexers/sites";
const CREATE = "POST /api/v1/indexers/sites";
const UPDATE = "PUT /api/v1/indexers/sites/site-1";
let api: ReturnType<typeof stubApiFetch>;

/** Replace one route for its next call only; later calls use the default again. */
function once(key: string, route: ApiRoute) {
  const original = api.routes[key]!;
  api.routes[key] = (call) => {
    api.routes[key] = original;
    return route(call);
  };
}

function toastText(): string {
  return mocks.toastError.mock.calls.flat().join(" ");
}

describe("useIndexerSites pending state", () => {
  beforeEach(() => {
    api = stubApiFetch({
      [LIST]: () => ({ body: [] }),
      [CREATE]: () => ({ status: 201, body: { id: "site-1" } }),
      [UPDATE]: () => ({ body: { id: "site-1" } }),
    });
    mocks.toastSuccess.mockReset();
    mocks.toastError.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
  });

  it("releases add loading after a thrown request, keeps the form, then saves on retry", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.setAddOpen(true);
      result.current.setNewSite(stagedAdd);
    });

    once(CREATE, () => {
      throw TRANSPORT_ERROR;
    });
    await act(async () => {
      await result.current.addSite().catch(() => undefined);
    });

    expect(result.current.addLoading).toBe(false);
    expect(result.current.addOpen).toBe(true);
    expect(result.current.newSite).toEqual(stagedAdd);
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to add site");
    expect(toastText()).not.toContain("leak.example");
    expect(toastText()).not.toContain("secret");

    const getsBeforeRetry = api.callsTo(LIST).length;
    await act(async () => {
      await result.current.addSite();
    });

    expect(result.current.addLoading).toBe(false);
    expect(result.current.addOpen).toBe(false);
    expect(result.current.newSite).toEqual(emptyAdd);
    expect(api.callsTo(CREATE).at(-1)!.body).toEqual({
      name: "Demo Indexer",
      url: "https://indexer.example/api",
      available_urls: ["https://indexer.example/api"],
      api_key: "test-key",
      supports_tv: true,
      supports_movies: false,
      cloudflare_protected: true,
      site_type: "torznab",
      enabled: true,
      categories_tv: "5000",
      categories_movies: "2000",
      priority: 100,
    });
    expect(mocks.toastSuccess).toHaveBeenCalledWith('Added indexer site "Demo Indexer"');
    await waitFor(() => expect(api.callsTo(LIST).length).toBeGreaterThan(getsBeforeRetry));
  });

  it("keeps the add dialog and form when the API returns an error", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.setAddOpen(true);
      result.current.setNewSite(stagedAdd);
    });

    once(CREATE, () => ({ status: 409, body: { detail: "name taken" } }));
    await act(async () => {
      await result.current.addSite();
    });

    expect(result.current.addLoading).toBe(false);
    expect(result.current.addOpen).toBe(true);
    expect(result.current.newSite).toEqual(stagedAdd);
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to add site");
    expect(api.callsTo(CREATE)[0]!.body).toEqual(
      expect.objectContaining({
        name: "Demo Indexer",
        url: "https://indexer.example/api",
        api_key: "test-key",
      }),
    );
  });

  it("releases edit loading after a thrown request, keeps the draft, then saves on retry", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.openEdit(existingSite);
    });
    act(() => {
      const current = result.current.editSite;
      if (!current) throw new Error("edit draft missing");
      result.current.setEditSite({ ...current, name: "Renamed Indexer", priority: 40 });
    });

    once(UPDATE, () => {
      throw TRANSPORT_ERROR;
    });
    await act(async () => {
      await result.current.saveEdit().catch(() => undefined);
    });

    expect(result.current.editLoading).toBe(false);
    expect(result.current.editOpen).toBe(true);
    expect(result.current.editSite).toMatchObject({
      id: "site-1",
      name: "Renamed Indexer",
      api_key: "test-key",
      priority: 40,
      url: "https://indexer.example/api",
    });
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to update site");
    expect(toastText()).not.toContain("leak.example");
    expect(toastText()).not.toContain("secret");

    const getsBeforeRetry = api.callsTo(LIST).length;
    await act(async () => {
      await result.current.saveEdit();
    });

    expect(result.current.editLoading).toBe(false);
    expect(result.current.editOpen).toBe(false);
    expect(result.current.editSite).toBeNull();
    expect(api.callsTo(UPDATE).at(-1)!.body).toEqual({
      name: "Renamed Indexer",
      url: "https://indexer.example/api",
      api_key: "test-key",
      supports_tv: true,
      supports_movies: false,
      cloudflare_protected: true,
      enabled: true,
      priority: 40,
    });
    expect(mocks.toastSuccess).toHaveBeenCalledWith('Updated "Renamed Indexer"');
    await waitFor(() => expect(api.callsTo(LIST).length).toBeGreaterThan(getsBeforeRetry));
  });

  it("keeps the edit dialog and draft when the API returns an error", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.openEdit(existingSite);
    });
    act(() => {
      const current = result.current.editSite;
      if (!current) throw new Error("edit draft missing");
      result.current.setEditSite({ ...current, name: "Renamed Indexer", priority: 40 });
    });

    once(UPDATE, () => ({ status: 422, body: { detail: "bad key" } }));
    await act(async () => {
      await result.current.saveEdit();
    });

    expect(result.current.editLoading).toBe(false);
    expect(result.current.editOpen).toBe(true);
    expect(result.current.editSite).toMatchObject({
      id: "site-1",
      name: "Renamed Indexer",
      api_key: "test-key",
      priority: 40,
    });
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to update site");
    expect(api.callsTo(UPDATE)[0]!.body).toEqual(
      expect.objectContaining({ name: "Renamed Indexer", api_key: "test-key" }),
    );
  });

  it("releases mirror loading after a thrown request, keeps the staged list, then saves on retry", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.openUrls(existingSite);
    });
    act(() => {
      result.current.setActiveUrl("https://mirror.example/api");
    });

    once(UPDATE, () => {
      throw TRANSPORT_ERROR;
    });
    await act(async () => {
      await result.current.saveUrls().catch(() => undefined);
    });

    expect(result.current.urlLoading).toBe(false);
    expect(result.current.urlOpen).toBe(true);
    expect(result.current.urlActive).toBe("https://mirror.example/api");
    expect(result.current.urlMirrors).toEqual(stagedMirrors);
    expect(mocks.toastError).toHaveBeenCalledWith("Failed to update mirrors");
    expect(toastText()).not.toContain("leak.example");
    expect(toastText()).not.toContain("secret");

    const getsBeforeRetry = api.callsTo(LIST).length;
    await act(async () => {
      await result.current.saveUrls();
    });

    expect(result.current.urlLoading).toBe(false);
    expect(result.current.urlOpen).toBe(false);
    expect(api.callsTo(UPDATE).at(-1)!.body).toEqual({
      url: "https://mirror.example/api",
      mirrors: stagedMirrors,
    });
    expect(mocks.toastSuccess).toHaveBeenCalledWith("Mirrors updated");
    await waitFor(() => expect(api.callsTo(LIST).length).toBeGreaterThan(getsBeforeRetry));
  });

  it("keeps the mirror dialog and staged list when the API returns an error", async () => {
    const { result } = await mountSites();
    act(() => {
      result.current.openUrls(existingSite);
    });
    act(() => {
      result.current.setActiveUrl("https://mirror.example/api");
    });

    once(UPDATE, () => ({ status: 422, body: { detail: "Mirror list rejected" } }));
    await act(async () => {
      await result.current.saveUrls();
    });

    expect(result.current.urlLoading).toBe(false);
    expect(result.current.urlOpen).toBe(true);
    expect(result.current.urlActive).toBe("https://mirror.example/api");
    expect(result.current.urlMirrors).toEqual(stagedMirrors);
    expect(mocks.toastError).toHaveBeenCalledWith("Mirror list rejected");
    expect(api.callsTo(UPDATE)[0]!.body).toEqual({
      url: "https://mirror.example/api",
      mirrors: stagedMirrors,
    });
  });
});
