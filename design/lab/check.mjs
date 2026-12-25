// node design/lab/check.mjs [item or collection,...] [page,page]   Opens every page and every saved version and reports:
// failed requests, script errors, outside requests, sideways scroll, and, for drawn pages, text under the WCAG AA contrast.
import { allPages, savedPages, withBrowser } from './tools.mjs';
const [only, pages] = process.argv.slice(2);
const wanted = ({ page }) => !pages || pages.split(',').includes(page.key);
// Each page at three widths in its own theme, and once in the other theme.
const sizes = ({ page, item }) => (Array.isArray(page.frame) ? [[...page.frame, '']] : [[360, 800, ''], [820, 1100, ''], [1440, 900, ''], [1440, 900, item.mode === 'light' ? 'dark' : 'light']]);
const views = [...allPages(only), ...savedPages(only)].filter(wanted).flatMap((job) => sizes(job).map(([w, h, mode]) => ({ ...job, w, h, mode })));

const inspect = (contrast) => {
  document.head.append(Object.assign(document.createElement('style'), { textContent: '*, *::before, *::after { transition: none !important; animation: none !important; }' }));
  const out = { wide: document.documentElement.scrollWidth - innerWidth, low: [] };
  if (!contrast) return out;
  const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgba = (c) => { canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = c; canvas.fillRect(0, 0, 1, 1); const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data; return [r, g, b, a / 255]; };
  const over = (f, b) => f.slice(0, 3).map((v, i) => v * f[3] + b[i] * (1 - f[3]));
  const lum = (c) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  // The ground comes from what is painted under the middle of the text, so shapes and bands behind it count. Images are skipped.
  const ground = (el, box) => {
    const stack = document.elementsFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    const from = stack.indexOf(el);
    if (from < 0) return null;
    const layers = [];
    for (const node of stack.slice(from)) {
      const s = getComputedStyle(node);
      if (/^(IMG|SVG|svg|path)$/.test(node.tagName) || s.backgroundImage.includes('url(') || s.backgroundImage.includes('gradient')) return null;
      for (const side of ['::after', '::before']) {
        const q = getComputedStyle(node, side);
        if (q.content === 'none' || q.display === 'none' || q.position !== 'absolute' || q.opacity === '0' || q.transform.startsWith('matrix(0')) continue;
        const host = node.getBoundingClientRect();
        const left = host.x + node.clientLeft + parseFloat(q.left), top = host.y + node.clientTop + parseFloat(q.top);
        const x = box.x + box.width / 2, y = box.y + box.height / 2;
        if (x < left || y < top || x > left + parseFloat(q.width) || y > top + parseFloat(q.height)) continue;
        if (q.backgroundImage !== 'none') return null;
        const c = rgba(q.backgroundColor);
        if (c[3] > 0) layers.push(c);
      }
      if (layers.some((c) => c[3] === 1)) break;
      const c = rgba(s.backgroundColor);
      if (c[3] > 0) layers.push(c);
      if (c[3] === 1) break;
    }
    return layers.reverse().reduce((b, c) => over(c, b), [255, 255, 255]);
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (walker.nextNode()) {
    const el = walker.currentNode.parentElement;
    if (!walker.currentNode.data.trim() || seen.has(el) || el.closest('script, style, .sr-only, [disabled], .is-off, .poster, [data-no-contrast]')) continue;
    seen.add(el);
    const range = document.createRange(); range.selectNodeContents(walker.currentNode);
    const box = range.getClientRects()[0];
    if (!box || box.width < 2) continue;
    if (box.top < 0 || box.bottom > innerHeight) { el.scrollIntoView({ block: 'center', behavior: 'instant' }); }
    const r = document.createRange(); r.selectNodeContents(walker.currentNode); const b = r.getClientRects()[0];
    const bg = ground(el, b); if (!bg) continue;
    const s = getComputedStyle(el);
    const fg = over(rgba(s.color), bg);
    const [a, z] = [lum(fg), lum(bg)].sort((x, y) => y - x);
    const ratio = (a + 0.05) / (z + 0.05);
    const size = parseFloat(s.fontSize), large = size >= 24 || (size >= 18.66 && s.fontWeight >= 700);
    if (parseFloat(s.webkitTextStrokeWidth) > 0) continue; // Outlined letters: the outline carries the contrast.
    if (ratio < (large ? 3 : 4.5) - 0.05) out.low.push(`${ratio.toFixed(1)} ${el.className?.toString().slice(0, 24) || el.tagName.toLowerCase()} "${walker.currentNode.data.trim().slice(0, 24)}"`);
  }
  return out;
};

const found = {};
const add = (id, key, kind, text) => { ((found[id] ??= {})[`${kind}: ${text}`] ??= new Set()).add(key); };
await withBrowser(views, 8, async ({ browser, base, next }) => {
  const page = await browser.newPage();
  let job;
  page.on('pageerror', (e) => add(job.id, job.page.key, 'script', e.message));
  page.on('response', (r) => { if (r.status() >= 400) add(job.id, job.page.key, 'request', `${r.status()} ${new URL(r.url()).pathname}`); });
  page.on('request', (r) => {
    const url = r.url();
    if (url.startsWith('data:') || url.startsWith('blob:')) return;
    if (!url.startsWith(base)) add(job.id, job.page.key, 'outside', url);
    else if (job.saved && !url.startsWith(`${base}/archive/`)) add(job.id, job.page.key, 'not in the archive', new URL(url).pathname);
  });
  for (; (job = next());) {
    await page.setViewportSize({ width: job.w, height: job.h });
    await page.goto(`${base}${job.url}${job.mode ? `?mode=${job.mode}` : ''}`, { waitUntil: 'load', timeout: 90_000 });
    const at = `${job.page.key}${job.mode ? `@${job.mode}` : ''}@${job.w}`;
    const { wide, low } = await page.evaluate(inspect, job.url.startsWith('/lab/d/'));
    if (wide > 0) add(job.id, at, 'scroll', `page is wider than ${job.w}`);
    for (const t of low) add(job.id, at, 'contrast', t);
  }
});
for (const id of Object.keys(found).sort()) { console.log(`\n${id}`); for (const [what, where] of Object.entries(found[id])) console.log(`  ${what}  [${[...where].slice(0, 4).join(', ')}${where.size > 4 ? ` +${where.size - 4}` : ''}]`); }
console.log(`\n${views.length} views, ${Object.keys(found).length} designs with findings`);
process.exitCode = Object.keys(found).length ? 1 : 0;
