import { createHash } from "node:crypto";
import { readFileSync, readdirSync } from "node:fs";
import { basename, dirname, join, relative, resolve, sep } from "node:path";

// These routes immediately redirect to a page that has its own screenshot.
const redirects = new Set([
  "/",
  "/dashboard/calendar",
  "/dashboard/system",
  "/dashboard/shows/[showId]/[seasonId]",
]);
const sections = ["features", "user-guide", "configuration", "advanced-features"];

export function appRoutes(files) {
  return files
    .filter((file) => /(^|\/)page\.[jt]sx?$/.test(file))
    .map(
      (file) =>
        "/" +
        file
          .split("/")
          .slice(0, -1)
          .filter((segment) => !segment.startsWith("("))
          .join("/"),
    )
    .filter((path) => !redirects.has(path) && path !== "/docs" && !path.startsWith("/docs/"));
}

export function checkScenes(scenes, routes) {
  const names = new Set();
  for (const scene of scenes) {
    if (!/^[a-z0-9-]+\.(png|jpg)$/.test(scene.file))
      throw new Error("Invalid screenshot name: " + scene.file);
    if (names.has(scene.file)) throw new Error("Duplicate screenshot: " + scene.file);
    if (!routes.includes(scene.path)) throw new Error("Unknown screenshot route: " + scene.path);
    names.add(scene.file);
  }
  for (const path of routes) {
    if (!scenes.some((s) => s.path === path))
      throw new Error("Add a screenshot and docs for " + path);
  }
  return names;
}

// A code example is not an illustration. Keep published paths relative to each document.
export function references(text, file, folder, names) {
  const result = new Set();
  const body = text
    .replace(/^[ \t]*(\x60{3}|~~~)[\s\S]*?^[ \t]*\1[ \t]*$/gm, "")
    .replace(/<!--[\s\S]*?-->|\{\/\*[\s\S]*?\*\/\}|\x60[^\x60\n]*\x60/g, "");
  for (const match of body.matchAll(/!\[([^\]]*)\]\(([^)\s]*screenshots\/[^)\s]+)\)/g)) {
    const [, alt, src] = match;
    const name = relative(folder, resolve(dirname(file), src));
    if (src.startsWith("/") || !names.has(name) || !alt.trim())
      throw new Error(file + ": invalid screenshot or missing alt text: " + src);
    result.add(name);
  }
  return result;
}

export function checkCoverage(web, scenes) {
  const gallery = join(web, "content/screenshots");
  const files = readdirSync(join(web, "src/app"), { recursive: true }).map((f) =>
    f.split(sep).join("/"),
  );
  const names = checkScenes(scenes, appRoutes(files));
  const readme = resolve(web, "../README.md");
  if (!references(readFileSync(readme, "utf8"), readme, gallery, names).has("dashboard.jpg")) {
    throw new Error("The README needs the dashboard screenshot");
  }
  const docs = join(web, "content/docs");
  const used = new Set();
  for (const doc of readdirSync(docs, { recursive: true }).filter((f) => /\.mdx?$/.test(f))) {
    const path = join(docs, doc);
    const images = references(readFileSync(path, "utf8"), path, gallery, names);
    if (!sections.includes(doc.split(sep)[0])) continue;
    if (!images.size) throw new Error(doc + ": add a local screenshot with descriptive alt text");
    const { pages } = JSON.parse(readFileSync(join(dirname(path), "meta.json"), "utf8"));
    if (!pages.includes(basename(doc).replace(/\.mdx?$/, "")))
      throw new Error(doc + ": add the page to meta.json");
    for (const file of images) used.add(file);
  }
  for (const file of names) {
    if (!used.has(file)) throw new Error("Add " + file + " to an illustrated feature guide");
  }
  return names;
}

// A changed scene or replacement poster needs a refresh even if no file was renamed.
export function captureInputs(web) {
  const inputs = new Map();
  const scripts = join(web, "scripts/screenshots");
  for (const name of ["library.mjs", "settings.mjs", "scenes.mjs", "render.mjs"]) {
    inputs.set(name, readFileSync(join(scripts, name), "utf8").replaceAll("\r\n", "\n"));
  }
  const sources = readFileSync(join(web, "content/docs/screenshot-sources.mdx"), "utf8");
  const media = join(scripts, "media");
  for (const entry of readdirSync(media, { withFileTypes: true })) {
    if (entry.name === ".DS_Store") continue;
    if (!entry.isFile() || !sources.includes("`" + entry.name + "`")) {
      throw new Error(
        "Document the public-domain source of " + entry.name + " in screenshot-sources.mdx",
      );
    }
    inputs.set("media/" + entry.name, readFileSync(join(media, entry.name)));
  }
  return inputs;
}

// Bind the checked-in set to its app version without comparing pixels across platforms.
export function fingerprint(version, images, inputs = new Map()) {
  const hash = createHash("sha256").update(version);
  const files = new Map([...inputs, ...images]);
  for (const name of [...files.keys()].sort()) {
    hash.update("\0" + name + "\0").update(createHash("sha256").update(files.get(name)).digest());
  }
  return hash.digest("hex");
}
