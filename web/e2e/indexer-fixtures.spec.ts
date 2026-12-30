import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { performance } from "node:perf_hooks";

// Reviewed, fabricated local pages only. The same inputs exercise NyaaSite in Python.
const cases = JSON.parse(
  readFileSync(resolve("../tests/fixtures/indexer_sites/qualification/browser.json"), "utf8"),
) as {
  case: string;
  before?: string;
  ready: string;
  ids: string[];
  challenge?: boolean;
}[];
const origin = "https://fixture.invalid";

for (const sample of cases) {
  test(`isolated indexer example · ${sample.case}`, async ({ browser }, info) => {
    const durations: number[] = [];
    const unexpected: string[] = [];
    let maxHeap = 0;
    for (let run = 0; run < 10; run++) {
      const context = await browser.newContext({
        serviceWorkers: "block",
        acceptDownloads: false,
        permissions: [],
        storageState: { cookies: [], origins: [] },
      });
      try {
        await context.route("**/*", async (route) => {
          const request = route.request();
          const url = new URL(request.url());
          if (
            url.origin !== origin ||
            !["/before", "/ready"].includes(url.pathname) ||
            request.method() !== "GET" ||
            request.resourceType() !== "document" ||
            url.search ||
            url.username ||
            url.password ||
            request.headers()["authorization"]
          ) {
            unexpected.push(request.resourceType());
            return route.abort();
          }
          return route.fulfill({
            contentType: "text/html",
            headers: {
              "Content-Security-Policy": "default-src 'none'; form-action 'none'; base-uri 'none'",
              ...(sample.challenge ? { "cf-mitigated": "challenge" } : {}),
            },
            body: url.pathname === "/before" ? sample.before : sample.ready,
          });
        });
        const page = await context.newPage();
        page.on("download", (download) => {
          unexpected.push("download");
          void download.cancel();
        });
        const metrics = await context.newCDPSession(page);
        await metrics.send("Performance.enable");
        const started = performance.now();
        if (sample.before) {
          await page.goto(origin + "/before");
          if (sample.case === "deferred") {
            await expect(page.locator("table.torrent-list")).toHaveCount(0);
            // The page changed after the first snapshot.
            await page.setContent(sample.ready);
          } else {
            const old = await page.locator("table.torrent-list").elementHandle();
            await page.goto(origin + "/ready");
            await expect(old!.evaluate((element) => element.isConnected)).rejects.toThrow();
          }
        }
        const response = sample.before ? null : await page.goto(origin + "/ready");
        const stopped = response?.headers()["cf-mitigated"] === "challenge";
        expect(stopped).toBe(Boolean(sample.challenge));
        const rows = stopped
          ? []
          : await page.locator("table.torrent-list tbody tr").evaluateAll((nodes) =>
              nodes.map((node) => ({
                title: node.querySelector("td:nth-child(2) a")?.textContent,
                size: node.querySelector("td:nth-child(4)")?.textContent,
                hash: node
                  .querySelector("td:nth-child(3) a")
                  ?.getAttribute("href")
                  ?.split(":")
                  .pop(),
                seeders: node.querySelector("td:nth-child(6)")?.textContent,
              })),
            );
        expect(rows).toEqual(
          sample.ids.map((hash) => ({ title: "Open Movie", size: "10 MB", hash, seeders: "3" })),
        );
        expect(JSON.stringify(rows)).not.toContain("synthetic-private");
        durations.push(performance.now() - started);
        const heap = (await metrics.send("Performance.getMetrics")).metrics.find(
          (m) => m.name === "JSHeapUsedSize",
        )!.value;
        await metrics.detach();
        maxHeap = Math.max(maxHeap, heap);
        expect(await context.cookies()).toEqual([]);
        const handle = await page.locator("body").elementHandle();
        await page.close();
        await expect(handle!.evaluate((node) => node.isConnected)).rejects.toThrow();
      } finally {
        await context.close();
      }
      expect(context.pages()).toHaveLength(0);
    }
    expect(unexpected).toEqual([]);
    durations.sort((a, b) => a - b);
    const measurement = {
      case: sample.case,
      runs: durations.length,
      ids: sample.ids,
      medianMs: +((durations[4] + durations[5]) / 2).toFixed(2),
      maxHeap,
      unexpected: unexpected.length,
      chromium: browser.version(),
    };
    await info.attach("controlled-read", {
      body: JSON.stringify(measurement),
      contentType: "application/json",
    });
  });
}
