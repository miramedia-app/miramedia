// One entry: render(look, page key, { mode }) -> HTML. Nothing is written to disk.
// Each file in pages/ exports an object: page key -> (look) => ({ title, ...shell options }) for app pages, or { title, area, body } for pages without the app frame.
import fs from 'node:fs';
import { doc } from './lib.mjs';
import { shell } from './parts.mjs';

const dir = new URL('./pages/', import.meta.url);
const files = fs.readdirSync(dir).filter((f) => f.endsWith('.mjs'));
// One broken file must not take the other pages with it.
const load = (f) => import(new URL(f, dir)).then((m) => m.default, (error) => { console.error(`pages/${f}:`, error); return {}; });
const PAGES = Object.assign({}, ...(await Promise.all(files.map(load))));

export const render = (look, key, { mode } = {}) => {
  if (!PAGES[key]) throw new Error(`No template for the page "${key}". Add it to a file in looks/pages/.`);
  const page = PAGES[key](look);
  const { title, area = 'app' } = page;
  return doc(look, key, { title, area, mode, body: area === 'app' ? shell(page) : page.body });
};
