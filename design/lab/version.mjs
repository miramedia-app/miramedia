// Saves a design as it looks now, so later changes can be compared with it.
//   node design/lab/version.mjs <item> "<what this version is>"    for example: 1-current "Before the new buttons"
//   node design/lab/version.mjs <set or collection> "<note>"  all its designs: looks, future
//   node design/lab/version.mjs list
// A version is a folder of plain HTML in design/archive/<collection>/<item>/v<n>/. Its styles, fonts and pictures are in
// design/archive/assets/, named by content, so versions share them and no later change can alter them.
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { ARCHIVE, COLLECTIONS, ROOT, find, pagesOf, versionsOf } from './collections.mjs';
import { start } from './server.mjs';

const [id, note] = process.argv.slice(2);
if (id === 'list') {
  for (const c of COLLECTIONS) for (const item of c.items()) for (const v of versionsOf(c, item.id)) console.log(`${item.id}  v${v.version}  ${v.date}  ${v.note}`);
  process.exit();
}
const inside = (key) => COLLECTIONS.flatMap((c) => c.items().filter((i) => [c.key, i.section].includes(key)).map((i) => i.id));
const ids = !id ? [] : find(id) ? [id] : inside(id);
if (!ids.length || !note) { console.error(ids.length ? 'Say what this version is: node design/lab/version.mjs <item> "<note>"' : `No design "${id ?? ''}". Use the id in the lab address (?d=...).`); process.exit(1); }

const { server, base } = await start();
const ASSET = /[^\s"'`()<>=,\\{}]+\.(?:css|js|mjs|webp|png|jpe?g|svg|woff2?|gif|ico)(?:\?[^\s"'`()<>,]*)?/g;
const saved = new Map(); // URL path -> file name in archive/assets
const files = new Map(); // file name -> content, written only when every page worked

const replaceAsync = async (text, pattern, fn) => {
  const found = [...new Set(text.match(pattern) ?? [])];
  const next = new Map(await Promise.all(found.map(async (f) => [f, await fn(f)])));
  return text.replace(pattern, (f) => next.get(f));
};
/** Saves one file and returns its name, or null when the text only looks like a file. */
const asset = (url) => {
  if (!saved.has(url.pathname)) saved.set(url.pathname, (async () => {
    const res = await fetch(url);
    if (!res.ok) return null;
    const ext = path.extname(new URL(res.url).pathname), stem = path.basename(url.pathname, ext).slice(0, 40);
    let body = Buffer.from(await res.arrayBuffer());
    if (ext === '.css') body = Buffer.from(await localize(body.toString(), res.url, './', CSS_ASSET));
    const name = `${stem}.${createHash('sha256').update(body).digest('hex').slice(0, 12)}${ext}`;
    files.set(name, body);
    return name;
  })());
  return saved.get(url.pathname);
};
// A stylesheet comment can name its own file, and then the file would wait for itself, so comments stay as they are.
const CSS_ASSET = new RegExp(String.raw`/\*[\s\S]*?\*/|${ASSET.source}`, 'g');
const localize = (text, from, prefix, pattern = ASSET) => replaceAsync(text, pattern, async (ref) => {
  if (ref.startsWith('/*')) return ref;
  if (/^(https?:|data:|\/\/)/.test(ref)) return ref;
  const name = await asset(new URL(ref, from));
  return name ? prefix + name : ref;
});

const save = async (id) => {
  const { c, item, pages } = find(id);
  const html = await Promise.all(pages.map(async (key) => {
    const res = await fetch(base + c.urlOf(id, key));
    if (!res.ok) throw new Error(`${key}: ${res.status}`);
    return [key, await localize(await res.text(), res.url, '../../../assets/')];
  }));
  const [last] = versionsOf(c, id);
  const dirOf = (n) => path.join(ARCHIVE, c.key, id, `v${n}`);
  const same = last && last.pages.join() === pages.join() && html.every(([key, text]) => fs.readFileSync(path.join(dirOf(last.version), `${key}.html`), 'utf8') === text);
  if (same) console.log(`${item.name} did not change since v${last.version}. Nothing saved.`);
  else {
    const version = (last?.version ?? 0) + 1, dir = dirOf(version);
    fs.mkdirSync(dir, { recursive: true });
    fs.mkdirSync(path.join(ARCHIVE, 'assets'), { recursive: true });
    for (const [name, body] of files) { const file = path.join(ARCHIVE, 'assets', name); if (!fs.existsSync(file)) fs.writeFileSync(file, body); }
    for (const [key, text] of html) fs.writeFileSync(path.join(dir, `${key}.html`), text);
    const commit = execFileSync('git', ['-C', ROOT, 'rev-parse', '--short', 'HEAD']).toString().trim();
    fs.writeFileSync(path.join(dir, 'version.json'), `${JSON.stringify({ version, date: new Date().toLocaleDateString('sv'), note, commit, pages }, null, 2)}\n`);
    console.log(`Saved ${item.name} as v${version}: ${pages.length} of ${pagesOf(c).length} page kinds, ${files.size} files. ${path.relative(process.cwd(), dir)}`);
  }
};
try { for (const one of ids) await save(one); } finally { server.close(); server.closeAllConnections(); }
