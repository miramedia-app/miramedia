// The lab server as a function, so the tools can start their own copy on a free port.
// /lab/ is the tool, /lab/d/<item>/<page>.html is a page drawn on request, the rest is design/ as files.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { ROOT, find, registry } from './collections.mjs';

const TYPES = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8', '.json': 'application/json', '.md': 'text/plain; charset=utf-8', '.tsv': 'text/plain; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.jpg': 'image/jpeg', '.webp': 'image/webp', '.ico': 'image/x-icon', '.webm': 'video/webm', '.woff2': 'font/woff2' };
// Product files that designs show. They stay where the app keeps them, so there is one copy.
const PRODUCT = { '/media/': '../web/scripts/screenshots/media', '/product/': '../web/public' };

/** The file for a URL path, or null when it is outside its folder or does not exist. */
const fileOf = (pathname) => {
  const alias = Object.keys(PRODUCT).find((a) => pathname.startsWith(a));
  const base = alias ? path.resolve(ROOT, PRODUCT[alias]) : ROOT;
  const file = path.resolve(base, `./${pathname.slice(alias ? alias.length : 1)}`);
  if (file !== base && !file.startsWith(base + path.sep)) return null;
  const target = fs.existsSync(file) && fs.statSync(file).isDirectory() ? path.join(file, 'index.html') : file;
  if (!fs.existsSync(target)) return null;
  // A link inside the folder must not lead out of it.
  return fs.realpathSync(target).startsWith(fs.realpathSync(base) + path.sep) ? target : null;
};

const send = (res, code, type, body) => { res.writeHead(code, { 'Content-Type': type, 'Cache-Control': 'no-cache' }); res.end(body); };
const go = (res, location) => { res.writeHead(302, { Location: location }); res.end(); };

const handle = (req, res) => {
  // Another website must not read the lab through a host name that it points to this computer.
  if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(req.headers.host ?? '')) return send(res, 403, 'text/plain', 'Open the lab at 127.0.0.1');
  const url = new URL(req.url, 'http://lab');
  const pathname = path.posix.normalize(decodeURIComponent(url.pathname));
  if (pathname === '/') return go(res, '/lab/');
  if (pathname === '/lab/' || pathname === '/lab') return send(res, 200, TYPES['.html'], fs.readFileSync(path.join(ROOT, 'lab/ui/index.html')));
  if (pathname === '/lab/registry.json') return send(res, 200, TYPES['.json'], JSON.stringify(registry()));
  const drawn = pathname.match(/^\/lab\/d\/([a-z0-9-]+)\/([a-z0-9-]+)\.html$/);
  if (drawn) {
    const hit = find(drawn[1]);
    if (!hit?.c.render || !hit.pages.includes(drawn[2]) || hit.c.urlOf(drawn[1], drawn[2]) !== pathname) return send(res, 404, 'text/plain', 'No such page');
    return send(res, 200, TYPES['.html'], hit.c.render(drawn[1], drawn[2], { mode: ['light', 'dark'].find((m) => m === url.searchParams.get('mode')) }));
  }
  const file = fileOf(pathname);
  if (!file) return send(res, 404, 'text/plain', 'Not found');
  if (path.basename(file) === 'index.html' && !pathname.endsWith('/') && !pathname.endsWith('.html')) return go(res, `${encodeURI(pathname)}/`);
  const type = TYPES[path.extname(file)] ?? 'application/octet-stream';
  // Inside the lab, a page made of files gets the same link and key behaviour as a drawn page.
  if (path.extname(file) === '.html' && req.headers['sec-fetch-dest'] === 'iframe') {
    const html = fs.readFileSync(file, 'utf8');
    return send(res, 200, type, html.includes('data-lab-page') ? html : `${html}<script src="/lab/ui/page.js" data-lab-page defer></script>`);
  }
  res.writeHead(200, { 'Content-Type': type, 'Cache-Control': 'no-cache' });
  return fs.createReadStream(file).pipe(res);
};

/** Starts the lab on 127.0.0.1. Port 0 picks a free port. */
export const start = (port = 0) => new Promise((resolve, reject) => {
  const server = http.createServer((req, res) => {
    try { handle(req, res); } catch (error) { console.error(req.url, error); if (!res.headersSent) send(res, 500, 'text/plain', 'The page failed to render. See the server log.'); else res.end(); }
  });
  server.on('error', reject);
  server.listen(port, '127.0.0.1', () => resolve({ server, base: `http://127.0.0.1:${server.address().port}` }));
});
