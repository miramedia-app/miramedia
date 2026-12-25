// Finds the collections: every design/<folder>/collection.mjs. The README describes the fields.
import fs from 'node:fs';
import path from 'node:path';
import { ROOT } from './root.mjs';

export { ROOT };
export const ARCHIVE = path.join(ROOT, 'archive');

const files = fs.readdirSync(ROOT).map((dir) => path.join(ROOT, dir, 'collection.mjs')).filter((f) => fs.existsSync(f));
export const COLLECTIONS = (await Promise.all(files.map((f) => import(f)))).map((m) => m.default).sort((a, b) => a.order - b.order);

export const pagesOf = (c) => c.groups.flatMap((g) => g.pages);
const itemPages = (c, item) => item.pages ?? pagesOf(c).map((p) => p.key);

/** The saved versions of an item, newest first: design/archive/<collection>/<item>/v<n>/version.json. */
export const versionsOf = (c, id) => {
  const dir = path.join(ARCHIVE, c.key, id);
  if (!fs.existsSync(dir)) return [];
  return fs.readdirSync(dir).filter((v) => /^v\d+$/.test(v)).map((v) => JSON.parse(fs.readFileSync(path.join(dir, v, 'version.json'), 'utf8'))).sort((a, b) => b.version - a.version);
};

/** Everything the browser needs, read again on each request so notes and versions are current. */
export const registry = () => COLLECTIONS.map((c) => ({
  key: c.key, title: c.title, sets: c.sets, sections: c.sections, groups: c.groups, thumbs: Object.keys(c.thumbs),
  items: c.items().map((item) => {
    const pages = itemPages(c, item);
    return { ...item, collection: c.key, pages, urls: Object.fromEntries(pages.map((p) => [p, c.urlOf(item.id, p)])), versions: versionsOf(c, item.id) };
  }),
}));

/** One item with its collection, or null. */
export const find = (id) => {
  for (const c of COLLECTIONS) { const item = c.items().find((i) => i.id === id); if (item) return { c, item, pages: itemPages(c, item) }; }
  return null;
};
