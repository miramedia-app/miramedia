// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SECRET_MASK } from "@/lib/secret-mask";
import { stubApiFetch } from "@/test-utils/api-fetch";
import SystemSettingsPage from "../page";
// The page loads its tabs on demand. Load this one here, so no wait below includes that time.
import "./general-tab";

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard/system/settings",
  useRouter: () => ({ replace: vi.fn(), push: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/components/dashboard-header", () => ({ DashboardHeader: () => null }));

const PUT_SETTINGS = "PUT /api/v1/system/settings";

let api: ReturnType<typeof stubApiFetch>;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function renderSettings(stored: { log_retention_days?: number; proxy?: string }) {
  api = stubApiFetch({
    "GET /api/v1/system/settings": () => ({
      body: {
        misc: {
          frontend_url: "https://old.example",
          log_retention_days: stored.log_retention_days,
        },
        cloudflare: { enabled: true, proxy: stored.proxy ?? "" },
        overrides: {},
        defaults: { misc: { log_retention_days: 30 } },
      },
    }),
    "GET /api/v1/system/settings/schema": () => ({ body: [] }),
    [PUT_SETTINGS]: () => ({ body: {} }),
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <SystemSettingsPage />
    </QueryClientProvider>,
  );
  await screen.findByDisplayValue("https://old.example", {}, { timeout: 15_000 });
}

function field(label: string) {
  const input = screen.getByText(label).parentElement?.querySelector("input");
  if (!input) throw new Error(`missing input for ${label}`);
  return input;
}

function type(input: HTMLInputElement, value: string) {
  fireEvent.change(input, { target: { value } });
}

async function save() {
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(api.callsTo(PUT_SETTINGS)).toHaveLength(1));
  return api.callsTo(PUT_SETTINGS)[0]!.body as {
    misc: Record<string, unknown>;
    cloudflare: Record<string, unknown>;
  };
}

describe("proxy with stored credentials", () => {
  it("sends only the new address when the admin types at the end of the field", async () => {
    await renderSettings({ proxy: SECRET_MASK });
    const proxy = field("Proxy");
    type(proxy, `${proxy.value}socks5://user:new@proxy.example:1080`);

    expect((await save()).cloudflare.proxy).toBe("socks5://user:new@proxy.example:1080");
  });

  it("sends the mask unchanged when the admin edits a different field", async () => {
    await renderSettings({ proxy: SECRET_MASK });
    type(field("Frontend URL"), "https://new.example");

    expect((await save()).cloudflare.proxy).toBe(SECRET_MASK);
  });

  it("keeps an address without credentials readable and editable", async () => {
    await renderSettings({ proxy: "http://proxy.example:80" });
    const proxy = field("Proxy");
    expect(proxy.value).toBe("http://proxy.example:80");
    expect(proxy.type).toBe("text");
    type(proxy, `${proxy.value}80`);

    expect((await save()).cloudflare.proxy).toBe("http://proxy.example:8080");
  });
});

describe("log retention", () => {
  it("shows a stored 0 and sends it back as 0", async () => {
    await renderSettings({ log_retention_days: 0 });
    expect(field("Log Retention (days)").value).toBe("0");
    type(field("Frontend URL"), "https://new.example");

    expect((await save()).misc.log_retention_days).toBe(0);
  });

  it("goes back to the default when the field is empty", async () => {
    await renderSettings({ log_retention_days: 45 });
    const retention = field("Log Retention (days)");
    type(retention, "");
    expect(retention.value).toBe("");
    expect(retention.placeholder).toBe("30");

    expect((await save()).misc.log_retention_days).toBeNull();
  });
});
