import { execFileSync } from "node:child_process";
import {
  constants,
  copyFileSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { captureInputs, checkCoverage, fingerprint } from "./coverage.mjs";
import { scenes } from "./scenes.mjs";

const web = fileURLToPath(new URL("../../", import.meta.url));
const gallery = join(web, "content/screenshots");
const checksum = join(web, "content/screenshots.sha256");
const { version } = JSON.parse(readFileSync(join(web, "package.json"), "utf8"));

function build(missing) {
  // Fumadocs resolves image imports before Chromium can capture a new feature.
  // Give only missing imports a temporary local file, even on the very first run.
  const temporary = [];
  try {
    for (const name of missing) {
      const source = name.endsWith(".png")
        ? "public/apple-touch-icon.png"
        : "scripts/screenshots/media/train.jpg";
      const path = join(gallery, name);
      copyFileSync(join(web, source), path, constants.COPYFILE_EXCL);
      temporary.push(path);
    }
    execFileSync("pnpm", ["build"], {
      cwd: web,
      stdio: "inherit",
      env: {
        ...process.env,
        NODE_ENV: "production",
        BASE_PATH: "",
        NEXT_PUBLIC_API_URL: "",
        PUBLIC_API_URL: "",
      },
    });
  } finally {
    for (const path of temporary) unlinkSync(path);
  }
}

async function main(args) {
  const [mode] = args;
  if (args.length > 1 || (mode && !["--check", "--verify", "--from-build"].includes(mode))) {
    throw new Error("Usage: pnpm run screenshots [--check | --verify | --from-build]");
  }
  const names = checkCoverage(web, scenes);
  const inputs = captureInputs(web);
  const readOnly = mode === "--check" || mode === "--verify";
  if (readOnly && !existsSync(gallery)) throw new Error("Missing gallery. Run make screenshots.");
  if (!readOnly) mkdirSync(gallery, { recursive: true });
  if (
    !lstatSync(gallery).isDirectory() ||
    lstatSync(checksum, { throwIfNoEntry: false })?.isSymbolicLink()
  ) {
    throw new Error("Screenshot outputs must not be symlinks");
  }
  const previous = new Map();
  for (const entry of readdirSync(gallery, { withFileTypes: true })) {
    if (entry.name === ".DS_Store") continue;
    if (!entry.isFile() || !names.has(entry.name))
      throw new Error("Unregistered screenshot: " + entry.name);
    previous.set(entry.name, readFileSync(join(gallery, entry.name)));
  }
  const missing = [...names].filter((name) => !previous.has(name));
  if (readOnly) {
    if (missing.length)
      throw new Error("Missing screenshots: " + missing.join(", ") + ". Run make screenshots.");
    if (
      !existsSync(checksum) ||
      readFileSync(checksum, "utf8").trimEnd() !== fingerprint(version, previous, inputs)
    ) {
      throw new Error(
        "Screenshots are stale for " +
          version +
          ". Run make screenshots and commit the images and web/content/screenshots.sha256.",
      );
    }
    console.log(
      "Verified " + names.size + " screenshots, their guides and the README for " + version,
    );
    if (mode === "--check") return;
  }

  if (!mode) build(missing);
  const { render } = await import("./render.mjs");
  console.log("Capturing " + names.size + " screenshots for " + version + " in Chromium");
  const images = await render(scenes);
  if (mode === "--verify") {
    console.log("Captured all scenes without changing the gallery");
    return;
  }
  const digest = fingerprint(version, images, inputs);
  for (const name of names) {
    const image = images.get(name);
    if (!previous.get(name)?.equals(image)) writeFileSync(join(gallery, name), image);
  }
  writeFileSync(checksum, digest + "\n");
  console.log("Saved " + images.size + " screenshots in web/content/screenshots");
}

main(process.argv.slice(2)).catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
