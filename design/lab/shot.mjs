// node design/lab/shot.mjs <item,item> <page,page | all> <width,width> [outDir]   Screenshots for a visual check. "page@light" or "page@dark" picks the theme.
import fs from 'node:fs';
import path from 'node:path';
import { allPages, withBrowser } from './tools.mjs';
const [ids, pages = 'all', widths = '1440', out = '/tmp/lab-shots'] = process.argv.slice(2);
fs.mkdirSync(out, { recursive: true });
const wanted = pages.split(',').map((p) => ({ key: p.split('@')[0], mode: p.split('@')[1] ?? '' }));
const jobs = allPages(ids).flatMap((job) => (pages === 'all' ? [{ mode: '' }] : wanted.filter((w) => w.key === job.page.key)).flatMap(({ mode }) => widths.split(',').map((w) => ({ ...job, mode, w: Number(w) }))));
await withBrowser(jobs, 4, async ({ browser, base, next }) => {
  for (let job; (job = next());) {
    const fixed = Array.isArray(job.page.frame);
    const [width, height] = fixed ? job.page.frame : [job.w, job.w < 700 ? 844 : 900];
    const page = await browser.newPage({ viewport: { width, height } });
    await page.goto(`${base}${job.url}${job.mode ? `?mode=${job.mode}` : ''}`, { waitUntil: 'load', timeout: 90_000 });
    await page.evaluate(() => document.fonts.ready);
    const file = path.join(out, `${job.id}-${job.page.key}${job.mode ? `-${job.mode}` : ''}-${width}.png`);
    await page.screenshot({ path: file, fullPage: !fixed, animations: 'disabled' });
    console.log(file);
    await page.close();
  }
});
