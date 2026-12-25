import { chromium } from "@playwright/test";
import { readFileSync, realpathSync } from "node:fs";
import { resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { installApiMock } from "../../e2e/fixtures.ts";
import { now, media, apiRoutes, routeIds, version } from "./library.mjs";

const origin = "https://demo.invalid";
const fixtures = fileURLToPath(new URL("./media/", import.meta.url));
const film = readFileSync(resolve(fixtures, "train.webm"));
const posters = new Map(media.map((m) => [m.id, resolve(fixtures, m.key + ".jpg")]));

// Serve only the local static export. The same UUID routes map to _shell in FastAPI.
async function localFiles(page, root, problems, scene) {
  await page.route("**/*", async (route) => {
    const url = new URL(route.request().url());
    try {
      if (url.origin !== origin) throw new Error("external URL");
      // Never serve the bundled login photo, even if a future layout shows it.
      if (url.pathname === "/images/login-background.jpg") return route.fulfill({ status: 204 });
      if (["image", "media"].includes(route.request().resourceType()))
        throw new Error("Unapproved media");
      const path = decodeURIComponent(url.pathname)
        .replace(/\/$/, "/index.html")
        .replace(/\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b/g, "_shell");
      const file = realpathSync(resolve(root, "." + path));
      if (!file.startsWith(root + sep)) throw new Error("path outside export");
      return await route.fulfill({ path: file });
    } catch {
      problems.push("Unexpected resource " + url.pathname);
      return route.abort();
    }
  });
  const mock = await installApiMock(page, apiRoutes(scene.file));
  await page.route(origin + "/api/v1/static/image/**", (route) => {
    const id = new URL(route.request().url()).pathname.split("/").pop().split(".")[0];
    const poster = posters.get(id);
    if (poster) return route.fulfill({ path: poster });
    problems.push("No approved poster for " + id);
    return route.abort();
  });
  // Returning a partial response makes the clip seekable in Chromium.
  const stream = "/api/v1/streams/movies/" + routeIds.movieId;
  await page.route(
    (url) => url.origin === origin && url.pathname === stream,
    (route) => {
      const range = route
        .request()
        .headers()
        .range?.match(/^bytes=(\d+)-(\d*)$/);
      const start = Number(range?.[1] ?? 0);
      const end = Math.min(Number(range?.[2] || film.length - 1), film.length - 1);
      if (start > end) return route.fulfill({ status: 416 });
      return route.fulfill({
        status: range ? 206 : 200,
        contentType: "video/webm",
        headers: {
          "accept-ranges": "bytes",
          ...(range ? { "content-range": "bytes " + start + "-" + end + "/" + film.length } : {}),
        },
        body: film.subarray(start, end + 1),
      });
    },
  );
  return mock;
}

async function crop(page, scene) {
  if (scene.full) return undefined;
  const inset = page.locator('[data-slot="sidebar-inset"]');
  const targets = scene.focus ? [scene.focus(page)].flat() : [inset];
  if (scene.focus) await targets.at(-1).scrollIntoViewIfNeeded();
  else await page.evaluate(() => window.scrollTo(0, 0));
  const first = await targets[0].boundingBox();
  const last = await targets.at(-1).boundingBox();
  const margin = scene.focus ? (scene.padding ?? 16) : 0;
  const x = Math.max(0, Math.round(first.x - margin));
  const y = Math.max(0, Math.round(first.y - margin));
  const right = Math.min(scene.width, Math.round(first.x + first.width + margin));
  const bottom = Math.min(scene.height, Math.round(last.y + last.height + margin));
  if (scene.focus && (first.y < -1 || last.y + last.height > scene.height + 1))
    throw new Error("Capture target does not fit in viewport");
  return { x, y, width: right - x, height: bottom - y };
}

async function capture(browser, root, scene, scenes) {
  const page = await browser.newPage({
    viewport: { width: scene.width, height: scene.height },
    deviceScaleFactor: scene.scale ?? 1,
    colorScheme: "dark",
    locale: "en-US",
    timezoneId: "UTC",
    serviceWorkers: "block",
    offline: true,
    reducedMotion: "reduce",
  });
  page.setDefaultTimeout(12000);
  const problems = [];
  let mock = { unhandled: [] };
  try {
    page.on("pageerror", (e) => problems.push(e.message));
    await page.clock.setFixedTime(scene.time ? new Date(scene.time) : now);
    // Register catch-all first, then API mocks and the two approved media routes.
    mock = await localFiles(page, root, problems, scene);
    const path = scene.path.replace(/\[(\w+)\]/g, (_, key) => routeIds[key]);
    const query = path === "/login/reset-password" ? "?token=example" : "";
    await page.goto(origin + path + "/" + query, { waitUntil: "domcontentloaded" });
    if (scene.path === "/login" && (await page.locator("header span").textContent()) !== version) {
      throw new Error(
        "The static export has a different version. Run make screenshots to rebuild it.",
      );
    }
    if (scene.tab) {
      const tab = page.getByRole("tab", { name: scene.tab, exact: true });
      await tab.click();
      // A panel can have tabs of its own. Read only the tabs beside this one.
      const list = page.getByRole("tablist").filter({ has: tab });
      const tabs = await list.getByRole("tab").allTextContents();
      const missing = tabs.filter(
        (label) => !scenes.some((s) => s.path === scene.path && s.tab === label.trim()),
      );
      if (missing.length)
        throw new Error("Add a documented screenshot for tab(s) " + missing.join(", "));
    }
    await scene.open?.(page);
    await page.getByText(scene.ready, { exact: true }).first().waitFor();
    if (scene.path === "/dashboard") {
      // Stat cards initially render their final value, then count up on animation frames.
      await page.evaluate(
        () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
      );
      await page.getByText("004", { exact: true }).waitFor();
    }
    await page.evaluate(async () => {
      await document.fonts.ready;
      const visible = [...document.images].filter((img) => img.getClientRects().length);
      await Promise.all(
        visible.map((img) => {
          img.loading = "eager";
          return img.decode();
        }),
      );
      // Allow the decoded posters and web fonts to reach the compositor before cropping.
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    });
    const clip = await crop(page, scene);
    const image = await page.screenshot({
      ...(scene.file.endsWith(".jpg") ? { type: "jpeg", quality: 92 } : { type: "png" }),
      clip,
      animations: "disabled",
      caret: "hide",
    });
    if (problems.length || mock.unhandled.length)
      throw new Error("Unexpected requests or browser errors");
    return image;
  } catch (error) {
    throw new Error(
      [scene.file, error.message, ...new Set([...problems, ...mock.unhandled])].join("\n"),
    );
  } finally {
    await page.close();
  }
}

// Keep the previous gallery intact unless every capture succeeds.
export async function render(scenes) {
  const root = realpathSync(fileURLToPath(new URL("../../out/", import.meta.url)));
  // Repaint complete tiles after the data replaces loading placeholders.
  const browser = await chromium.launch({
    args: ["--disable-partial-raster", "--run-all-compositor-stages-before-draw"],
  });
  const output = new Map();
  try {
    for (let i = 0; i < scenes.length; i += 3) {
      const batch = scenes.slice(i, i + 3);
      await Promise.all(
        batch.map(async (scene) => {
          output.set(scene.file, await capture(browser, root, scene, scenes));
        }),
      );
    }
    return output;
  } finally {
    await browser.close();
  }
}
