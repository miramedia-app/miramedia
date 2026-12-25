import { defineConfig } from "vitest/config";
import { fileURLToPath } from "node:url";

// Unit tests only: no network and no generated artifacts, so `pnpm test` works on
// a clean install. Tests run in Node. A component test selects jsdom with
// `// @vitest-environment jsdom` in its first line.
export default defineConfig({
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
  },
});
