import { defineConfig } from "orval";

// Typed fetch functions generated from public/openapi.json by `pnpm run openapi:orval`
// (part of `make openapi`). Output is committed. One file per API tag.
export default defineConfig({
  miramedia: {
    input: {
      target: "./public/openapi.json",
    },
    output: {
      mode: "tags-split",
      target: "src/lib/api/gen/endpoints",
      schemas: "src/lib/api/gen/models",
      client: "fetch",
      clean: true,
      override: {
        mutator: { path: "src/lib/api/fetch.ts", name: "apiFetch" },
        // Return the success body; the mutator throws ApiError on non-2xx.
        fetch: { includeHttpResponseReturnType: false },
        // FastAPI operation ids end in the route (`list_watchlists_api_v1_…`);
        // keep the function part, camel-cased: `listWatchlists`.
        operationName: (operation) =>
          String(operation.operationId ?? "")
            .replace(/_api_v1_.*$/, "")
            .replace(/_([a-z0-9])/g, (_match, char: string) => char.toUpperCase()),
      },
    },
  },
});
