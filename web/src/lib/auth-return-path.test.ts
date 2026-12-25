import { afterEach, describe, expect, it, vi } from "vitest";

import { loginPathWithReturn, returnPath } from "@/lib/auth";

function at(pathname: string, search = "") {
  vi.stubGlobal("window", { location: { origin: "https://media.test", pathname, search } });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("return address of the login", () => {
  it("opens the page that the visitor asked for", () => {
    at("/dashboard/shows/", "?q=a&p=2");
    const login = loginPathWithReturn();
    expect(returnPath(new URLSearchParams(login.split("?")[1]).get("next"))).toBe(
      "/dashboard/shows/?q=a&p=2",
    );
  });

  it("works below a URL prefix", () => {
    vi.stubEnv("NEXT_PUBLIC_BASE_PATH", "/media");
    at("/media/dashboard/");
    expect(loginPathWithReturn()).toBe("/login?next=%2Fmedia%2Fdashboard%2F");
    expect(returnPath("/dashboard/")).toBeNull();
  });

  it.each([
    null,
    "",
    "https://evil.test/dashboard",
    "//evil.test/dashboard",
    "/\\evil.test/dashboard",
    "javascript:alert(1)",
    "/login",
    "/dashboard/../api/v1/auth/logout",
    "/dashboardx",
  ])("refuses %s", (next) => {
    at("/login/");
    expect(returnPath(next)).toBeNull();
  });
});
