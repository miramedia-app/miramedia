// @vitest-environment jsdom
import { readFileSync } from "node:fs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { stubApiFetch } from "@/test-utils/api-fetch";
import { StatusRecoveryPanel } from "./recovery-panel";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function show() {
  stubApiFetch({
    "GET /api/v1/diagnostics/recovery": () => ({
      body: {
        generated_at: "2026-01-01T00:00:00Z",
        app_version: "1.2.0",
        database_revision: "abc123",
        app_revision: "abc123",
        components: [{ name: "Movies", path: "/data/movies", need: "own_backup" }],
        secrets: ["auth.token_secret"],
      },
    }),
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <StatusRecoveryPanel enabled />
    </QueryClientProvider>,
  );
}

it("copies the report and each command", async () => {
  const writeText = vi.fn(async (_text: string) => {});
  vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
  show();
  expect(await screen.findByText("Your own backup")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(JSON.parse(writeText.mock.calls[0][0]).database_revision).toBe("abc123");
  fireEvent.click(screen.getByRole("button", { name: /^Copy the command: Restore/ }));
  expect(writeText.mock.calls[1][0]).toContain("pg_restore");
});

it("has the same commands as the guide", async () => {
  show();
  await screen.findByText("Your own backup");
  const guide = readFileSync("content/docs/advanced-features/backup-and-restore.mdx", "utf8");
  const words = (text: string) => text.replace(/\s+/g, " ").trim();
  const commands = [...document.querySelectorAll("pre")].map((pre) => words(pre.textContent ?? ""));
  expect(commands).toHaveLength(10);
  for (const command of commands) expect(words(guide)).toContain(command);
});
