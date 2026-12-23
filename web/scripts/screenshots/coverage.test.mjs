import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import {
  appRoutes,
  captureInputs,
  checkCoverage,
  checkScenes,
  fingerprint,
  references,
} from "./coverage.mjs";

const dashboard = { file: "dashboard.jpg", path: "/dashboard" };

test("a new page in a route group needs a scene, including dynamic pages", () => {
  const routes = appRoutes([
    "page.tsx",
    "(docs)/docs/[[...slug]]/page.tsx",
    "(app)/dashboard/page.tsx",
    "(app)/dashboard/new/[id]/page.tsx",
    "(app)/dashboard/new/layout.tsx",
  ]);
  assert.throws(() => checkScenes([dashboard], routes), /dashboard\/new\/\[id\]/);
  const detail = { file: "detail.png", path: "/dashboard/new/[id]" };
  assert.doesNotThrow(() => checkScenes([dashboard, detail], routes));
  assert.throws(
    () => checkScenes([dashboard, detail], [dashboard.path]),
    /Unknown screenshot route/,
  );
});

test("a scene cannot overwrite another image or write outside the gallery", () => {
  const check = (file) => checkScenes([dashboard, { ...dashboard, file }], [dashboard.path]);
  assert.throws(() => check(dashboard.file), /Duplicate screenshot/);
  assert.throws(() => check("../outside.png"), /Invalid screenshot name/);
});

test("only published local images with alt text count as illustrations", () => {
  const parse = (text) =>
    references(text, "docs/features/item.mdx", "screenshots", new Set(["item.jpg"]));
  const image = "![Library](../../screenshots/item.jpg)";
  assert.deepEqual(
    parse(
      [
        "~~~md",
        image,
        "~~~",
        "<!--" + image + "-->",
        "{/*" + image + "*/}",
        "\x60" + image + "\x60",
      ].join("\n"),
    ),
    new Set(),
  );
  assert.deepEqual(parse(image), new Set(["item.jpg"]));
  for (const src of [
    "../screenshots/item.jpg",
    "../../screenshots/other.jpg",
    "https://example.org/screenshots/item.jpg",
  ]) {
    assert.throws(() => parse("![Library](" + src + ")"), /invalid screenshot/);
  }
  assert.throws(() => parse(image.replace("Library", " ")), /alt text/);
});

test("guide, navigation, README and scene coverage must agree", (t) => {
  const root = mkdtempSync(join(tmpdir(), "miramedia-guides-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const web = join(root, "web");
  const guides = join(web, "content/docs/user-guide");
  const app = join(web, "src/app/dashboard");
  mkdirSync(app, { recursive: true });
  mkdirSync(guides, { recursive: true });
  writeFileSync(join(app, "page.tsx"), "");
  writeFileSync(join(root, "README.md"), "![Demo](web/content/screenshots/dashboard.jpg)");
  const guide = join(guides, "new.mdx");
  const check = () => checkCoverage(web, [dashboard, { ...dashboard, file: "mobile.jpg" }]);
  writeFileSync(guide, "No illustration yet");
  assert.throws(check, /add a local screenshot/);
  writeFileSync(guide, "![Demo](../../screenshots/dashboard.jpg)");
  writeFileSync(join(guides, "meta.json"), JSON.stringify({ pages: [] }));
  assert.throws(check, /meta.json/);
  writeFileSync(join(guides, "meta.json"), JSON.stringify({ pages: ["new"] }));
  assert.throws(check, /mobile.jpg/);
  writeFileSync(
    guide,
    "![Demo](../../screenshots/dashboard.jpg)\n![Phone](../../screenshots/mobile.jpg)",
  );
  assert.doesNotThrow(check);
  writeFileSync(join(root, "README.md"), "![Demo](web/content/screenshots/mobile.jpg)");
  assert.throws(check, /README/);
});

test("new media needs a source record and a changed scene invalidates the gallery", (t) => {
  const web = mkdtempSync(join(tmpdir(), "miramedia-media-"));
  t.after(() => rmSync(web, { recursive: true, force: true }));
  const scripts = join(web, "scripts/screenshots");
  mkdirSync(join(scripts, "media"), { recursive: true });
  mkdirSync(join(web, "content/docs"), { recursive: true });
  for (const name of ["library", "settings", "scenes", "render"])
    writeFileSync(join(scripts, name + ".mjs"), "");
  const sources = join(web, "content/docs/screenshot-sources.mdx");
  writeFileSync(sources, "");
  writeFileSync(join(scripts, "media/example.jpg"), "first");
  assert.throws(() => captureInputs(web), /example.jpg/);
  writeFileSync(sources, "`example.jpg`");
  const checksum = () => fingerprint("1.0.0", new Map(), captureInputs(web));
  const original = checksum();
  writeFileSync(join(scripts, "media/example.jpg"), "replacement");
  const replaced = checksum();
  assert.notEqual(replaced, original);
  writeFileSync(join(scripts, "scenes.mjs"), "updated");
  assert.notEqual(checksum(), replaced);
});

test("the checksum detects stale releases, replaced files and partial sets in any order", () => {
  const files = new Map([
    ["a.png", "one"],
    ["b.jpg", "two"],
  ]);
  const expected = fingerprint("1.0.0", files);
  assert.equal(fingerprint("1.0.0", new Map([...files].reverse())), expected);
  assert.notEqual(fingerprint("1.0.1", files), expected);
  files.set("a.png", "new");
  assert.notEqual(fingerprint("1.0.0", files), expected);
  files.delete("a.png");
  assert.notEqual(fingerprint("1.0.0", files), expected);
});
