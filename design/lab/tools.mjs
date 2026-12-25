// Shared by the tools: a lab on a free port, a browser, and a pool that stops both at the end.
import { createRequire } from 'node:module';
import path from 'node:path';
import { COLLECTIONS, ROOT, find, pagesOf, versionsOf } from './collections.mjs';
import { start } from './server.mjs';

export { ROOT, find };
/** Every page of every item: { c, id, page, url }. Pick items by id or by collection, for example "looks,1-current". */
export const allPages = (only) => {
  const pick = only?.split(',');
  return COLLECTIONS.flatMap((c) => c.items().filter((i) => !pick || pick.includes(c.key) || pick.includes(i.id)).flatMap((item) => pagesOf(c).filter((p) => !item.pages || item.pages.includes(p.key)).map((page) => ({ c, item, id: item.id, page, group: c.groups.find((g) => g.pages.some((p) => p.key === page.key)).key, url: c.urlOf(item.id, page.key) }))));
};
export const savedPages = (only) => {
  const pick = only?.split(',');
  return COLLECTIONS.flatMap((c) => c.items().filter((i) => !pick || pick.includes(c.key) || pick.includes(i.id)).flatMap((item) => versionsOf(c, item.id).flatMap((v) => v.pages.map((key) => ({ c, item, id: `${item.id} v${v.version}`, saved: true, page: pagesOf(c).find((p) => p.key === key) ?? { key, frame: 'page' }, url: `/archive/${c.key}/${item.id}/v${v.version}/${key}.html` })))));
};
export const withBrowser = async (jobs, workers, work) => {
  const { chromium } = createRequire(path.join(ROOT, '../web/package.json'))('@playwright/test');
  const { server, base } = await start();
  const browser = await chromium.launch();
  const queue = [...jobs];
  try { await Promise.all(Array.from({ length: workers }, () => work({ browser, base, next: () => queue.shift() }))); }
  finally { await browser.close(); server.close(); server.closeAllConnections(); }
};
