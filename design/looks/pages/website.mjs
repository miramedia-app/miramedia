// Project home page and the docs: web/src/app/(docs), web/content/docs, docs-search.tsx, api-reference.tsx (Scalar).
import { SHOWS, VERSION } from '../library.mjs';
import { badge, btn, code, icon, list, mark, mediaGrid, note, posterCard, stat, stats, two } from '../parts.mjs';

const GITHUB = 'https://github.com/miramedia-app/miramedia';
const DOCS_URL = 'https://miramedia-app.github.io/miramedia/';
const ghIcon = '<img class="dx-gh" src="/product/images/github.svg" alt="" width="20" height="20">';
const web = (title, body) => ({ title, area: 'website', body: `${body}` });

/* A scaled, non-interactive picture of the app, built from the real parts. */
const shot = (inner, cls = '') => `<div class="shot ${cls}" role="img" aria-label="MiraMedia dashboard"><div class="shot-in" inert>${inner}</div></div>`;
const dashboardShot = () => shot(`${stats([stat('Shows', '003', 'Total tracked shows'), stat('Movies', '004', 'Total tracked movies'), stat('Requests', '002', 'Pending media requests'), stat('Torrents', '003', 'Active torrents/NZBs')])}<h2 class="shot-h">Trending Shows</h2>${mediaGrid(SHOWS.map((m) => posterCard(m, m.missing ? { action: 'Add', v: 'primary' } : {})), { row: true })}`);
const dl = (name, file, kind, q, pct, speed) => ({ cells: [two(name, file), badge(kind, 'line'), badge(q, 'line'), `<div class="meter"><div class="progress"><i style="width:${pct}%"></i></div><p><span>${speed}</span><span>${pct}%</span></p></div>`, badge('Downloading')] });
const torrentsShot = () => shot(list({ scroll: true, label: 'Torrents', cols: [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Type', w: '80px' }, { label: 'Quality', w: '90px' }, { label: 'Progress', w: 'minmax(160px,1.3fr)', m: 'wide' }, { label: 'Status', w: '116px', m: 'status' }], rows: [dl('The Exploits of Elaine (1914)', 'The Exploits of Elaine 1914 S01E07 720p', 'Show', '720p', 14, '681.0 KB/s'), dl('The General (1926)', 'The General 1926 720p', 'Movie', '720p', 39, '1.8 MB/s'), dl('The Lost World (1925)', 'The Lost World 1925 1080p', 'Movie', '1080p', 72, '2.7 MB/s')] }), 'shot-list');

/* ---------- Docs frame ---------- */
const TREE = [
  ['Introduction', 'docs-home'],
  ['Get Started', [['Quick Start'], ['Installation', '', []]]],
  ['Guides', [['Using the App', '', []], ['Configuration', '', []], ['How It Works', '', ['Overview', 'TV & Movies', 'Search & Scoring', ['Downloads & Imports', 'docs-guide'], 'Streaming', 'Requests', 'Encodes', 'Users & Auth']]]],
  ['Reference', [['Advanced Features', '', []], ['Troubleshooting'], ['API Reference', 'api-reference'], ['Screenshot sources'], ['Contributing', '', []]]],
];
const navLink = (label, key, active, cls = '') => `<a class="dx-i ${cls}" href="${key ? `${key}.html` : '#'}"${key && key === active ? ' aria-current="page"' : ''}>${label}</a>`;
const treeItem = ([label, key = '', kids], active) => {
  if (!kids) return navLink(label, key, active);
  const open = kids.some((k) => Array.isArray(k) && k[1] === active);
  const kidHtml = kids.map((k) => (Array.isArray(k) ? navLink(k[0], k[1], active, 'dx-sub') : navLink(k, '', active, 'dx-sub'))).join('');
  return `<details class="dx-d"${open ? ' open' : ''}><summary class="dx-i">${label}${icon('chevron-right')}</summary>${kidHtml}</details>`;
};
const tree = (active) => TREE.map(([title, items, kids]) => (typeof items === 'string' ? navLink(title, items, active, 'dx-top') : `<p class="dx-g">${title}</p>${items.map((i) => treeItem(i, active)).join('')}`)).join('');
const bar = '<header class="dx-bar"><a class="dx-brand" href="docs-home.html">' + mark() + '<span>MiraMedia Docs</span></a><span class="grow"></span>' + btn('Search', { v: 'ghost', icon: 'search', only: true }) + btn('Open sidebar', { v: 'ghost', icon: 'panel-left', only: true }) + '</header>';
const searchBtn = `<button type="button" class="dx-search">${icon('search')}<span>Search</span><kbd>⌘</kbd><kbd>K</kbd></button>`;
const side = (active) => `<aside class="dx-side"><div class="dx-side-h"><a class="dx-brand" href="docs-home.html">${mark()}<span>MiraMedia Docs</span></a>${btn('Collapse sidebar', { v: 'ghost', icon: 'panel-left', only: true, size: 'sm' })}</div>${searchBtn}<nav class="dx-nav" aria-label="Docs">${tree(active)}</nav><footer class="dx-side-f"><a class="btn btn-ghost btn-icon" href="${GITHUB}" aria-label="GitHub">${ghIcon}</a><span class="dx-theme">${btn('Light', { v: 'ghost', icon: 'sun', only: true, size: 'sm' })}${btn('Dark', { v: 'ghost', icon: 'moon', only: true, size: 'sm' })}</span></footer></aside>`;
const tocBox = (items, current) => `<aside class="dx-toc" aria-label="On this page"><p>${icon('list')}On this page</p><ul>${items.map((t, i) => `<li><a href="#"${i === current ? ' aria-current="true"' : ''}>${t}</a></li>`).join('')}</ul></aside>`;
const tocBar = (label) => `<button type="button" class="dx-tocbar"><i class="dx-ring"></i><span>${label}</span>${icon('chevron-down')}</button>`;
const docs = ({ title, active, toc, current = 0, tocLabel = title, article, over = '' }) => web(title, `<a class="skip" href="#main">Skip to content</a>
<div class="dx">${bar}${side(active)}<div class="dx-wrap">${tocBar(tocLabel)}<main id="main" class="dx-main"><article class="dx-doc">${article}</article>${tocBox(toc, current)}</main></div></div>${over}`);

const prose = (list) => list.join('');
const callout = note(`With the native client and a split ${code('incomplete_torrent_path')}, a finished torrent stays reported as <b>downloading at 100%</b> until the incomplete → completed move actually lands on disk. That keeps the import sweep from reading a half-moved directory. A move that never lands is re-issued after 60 seconds and logs a ${code('WARNING')}, so a torrent parked at 100% for minutes is a signal to check <b>System → Logs</b>.`);

const homeArticle = prose([
  '<h1>Introduction</h1><p class="dx-lead">A self-hosted PVR for movies and TV shows — track your library, find releases, download, and import automatically.</p>',
  "<p>MiraMedia is a self-hosted media manager for movies and TV shows. It tracks your library, knows what's missing, finds release candidates through your configured indexers, sends them to a download client, and imports finished downloads into a clean, predictable folder layout. Subtitles, metadata, requests, streaming, and notifications round out the rest.</p>",
  "<p>It is opinionated where it matters and configurable where it counts: sensible defaults out of the box, with deep tuning available for scoring, naming, language preferences, and external integrations. If you've used Sonarr and Radarr, think of MiraMedia as both of them in a single app.</p>",
  dashboardShot(),
  '<p class="dx-cap">The screenshots use <a href="#">public-domain films and serials</a> with sample accounts and activity.</p>',
  '<h2>Core capabilities</h2><ul>',
  ['<b>TV and movies</b> — track shows season-by-season and episode-by-episode, with continuous download for upcoming releases.', '<b>Native torrent client</b> — a libtorrent-based client is built in, with an optional incomplete/completed folder split. External clients (qBittorrent, Transmission, SABnzbd) work just as well.', '<b>Metadata</b> — TVmaze + Cinemeta out of the box (no API key), TMDB and TVDB optional.', '<b>Streaming</b> — play movies and episodes in the browser, with on-the-fly subtitle conversion.'].map((t) => `<li>${t}</li>`).join(''),
  '</ul><h2>Where to next</h2><ul>',
  ['<b><a href="#">Quick Start</a></b> — the fastest path from zero to a running instance.', '<b><a href="#">Installation</a></b> — Docker Compose deployment.', `<b><a href="#">Troubleshooting</a></b> — common issues and how to dig into logs.`].map((t) => `<li>${t}</li>`).join(''),
  '</ul>',
]);

const guideArticle = prose([
  '<p class="dx-crumb">How It Works</p><h1>Downloads &amp; Imports</h1><p class="dx-lead">From a chosen release to organized files — and how broken imports recover.</p>',
  '<h2>Download → link → import</h2><ol>',
  [`The chosen release is sent to the active <a href="#">download client</a> (native, qBittorrent, Transmission, or SABnzbd).`, 'A file record is created linking the download to the episode/movie. Duplicates (same media + quality + variant) are skipped.', `When the download finishes, the import pipeline runs on the next sweep (every ${code('misc.import_sweep_interval_minutes')}, default 5). You can also import on demand from the UI.`].map((t) => `<li>${t}</li>`).join(''),
  `</ol>${torrentsShot()}${callout}`,
  '<h2>Import pipeline</h2><ul>',
  [`Filenames are parsed with ${code('guessit')} (plus anime-aware fallbacks): season / episode (${code('S01E01')}, ${code('1x01')}, absolute numbering), movie video selection, subtitle language + forced/SDH flags.`, 'Optional ffprobe analysis reads the true height, codec, and HDR. When ffprobe is missing or fails, the filename is used.', `Files are <b>hard-linked</b> into the library folder. Same-filesystem links are instant and idempotent (re-running is safe). Cross-filesystem falls back to a copy with a free-space check.`, `Each file gets a per-file status: ${['imported', 'pending', 'failed_no_match', 'failed_io', 'ambiguous'].map(code).join(', ')}.`].map((t) => `<li>${t}</li>`).join(''),
  '</ul>',
]);

const GUIDE_TOC = ['Download → link → import', 'Import pipeline', 'Download directory housekeeping', 'Archives inside downloads', 'Integrity audit (optional)', 'Imports', 'Library scan', 'Manual add', 'Power tools'];

const HITS = [
  ['Downloads &amp; Imports', 'How It Works', [['Download → link → import', 'download → link → <mark>import</mark>'], ['Import pipeline', '<mark>Import</mark> pipeline'], ['Imports', '<mark>Imports</mark>']]],
  ['Importing Media', 'Using the App', []],
];
const searchOver = `<div class="layer dx-layer"><div class="scrim"></div><div class="dx-find" role="dialog" aria-modal="true" aria-label="Search"><div class="dx-find-h">${icon('search')}<input class="dx-find-i" aria-label="Search" value="import"><kbd>ESC</kbd></div><ul class="dx-hits" aria-label="Results">${HITS.map(([page, group, heads]) => `<li><a class="dx-hit dx-hit-p" href="#">${icon('file-text')}<span><b>${page}</b><small>${group}</small></span></a>${heads.map(([, html]) => `<a class="dx-hit dx-hit-h" href="#"><span class="dx-hash" aria-hidden="true">#</span><span>${html}</span></a>`).join('')}</li>`).join('')}</ul></div></div>`;

/* ---------- API reference (Scalar) ---------- */
const TAGS = ['core', 'auth', 'users', 'openid', 'shows', 'episodes', 'seasons', 'torrents', 'movies', 'imports', 'notifications', 'events', 'indexers', 'system', 'prune', 'playback', 'watchlists'];
const OPS = [['Hello World', '/api/v1/health'], ['Health Details', '/api/v1/health/details'], ['Get Features', '/api/v1/features'], ['Get Dashboard Summary', '/api/v1/dashboard/summary'], ['Serve Image', '/api/v1/static/image/{filename}']];
const get = '<span class="dx-get">GET</span>';
const apiSide = `<nav class="api-nav" aria-label="API"><label class="api-find">${icon('search')}<input class="input" placeholder="Search" aria-label="Search the API"><kbd>⌘</kbd><kbd>K</kbd></label><a class="api-i" href="#">Introduction</a>${TAGS.map((t, i) => (i ? `<a class="api-i" href="#">${t}${icon('chevron-right')}</a>` : `<a class="api-i is-open" href="#">${t}${icon('chevron-down')}</a>${OPS.map(([n]) => `<a class="api-i api-sub" href="#">${n}${get}</a>`).join('')}`)).join('')}</nav>`;
const apiMain = `<div class="api-main"><p class="api-ver">${badge(VERSION, 'line')}${badge('OpenAPI 3.1.0', 'line')}</p><h1>MiraMedia</h1><a class="api-dl" href="#">Download OpenAPI Document</a>
<section class="api-box"><header><b>Authentication</b>${btn('Select Auth Type', { v: 'ghost', end: 'chevron-down', size: 'sm' })}</header><p class="muted">No authentication selected</p></section>
<section class="api-box"><header><b>Client Libraries</b></header><div class="api-tabs" role="tablist">${['Shell', 'Ruby', 'Node.js', 'PHP', 'Python', 'More'].map((t, i) => `<button type="button" role="tab" aria-selected="${i === 0}">${t}</button>`).join('')}</div><p class="mono api-curl">Shell Curl</p></section>
<h2 class="api-tag">core</h2><section class="api-box"><header><b>Operations</b></header><ul class="api-ops">${OPS.map(([, p]) => `<li>${get}<span class="mono">${p}</span></li>`).join('')}</ul></section></div>`;

/* ---------- Project home page ---------- */
const GROUPS = [
  ['Discovery &amp; metadata', ['Native metadata provider (TVmaze + Cinemeta), no API key needed; optional TMDB / TVDB', 'IMDb-ID-based identification and folder naming, fully templated naming scheme', 'Configurable media libraries (split shows/movies across multiple roots)'], 'compass'],
  ['Acquisition', ['Native torrent indexer with 16 preloaded sites and per-site mirror failover', 'Native libtorrent download client; or qBittorrent / Transmission / SABnzbd', 'Configurable scoring engine with per-library rulesets', 'Continuous download: auto-grab missing episodes and movies'], 'download'],
  ['Import &amp; library management', ['Robust import pipeline with guessit filename parsing and ffprobe analysis', 'Import recovery dashboard: inspect, remap, retry, or ignore failed imports', 'Library scanner to ingest existing on-disk media', 'Optional encode queue and library prune, both off by default'], 'folder-input'],
  ['Playback &amp; extras', ['Personal watchlists, Watch Next, an upcoming release calendar, and saved playback progress', 'In-browser streaming of the original file', 'Subtitle management via native search, or optional Bazarr', 'Optional media request system, with Overseerr/Jellyseerr support'], 'play'],
  ['Operations', ['System status for storage, database connections, scheduled tasks, and notification delivery', 'OAuth/OIDC + email-password auth', 'Notifications: email, Pushover, Gotify, Ntfy', 'Database-backed system logs, viewable in-app'], 'activity'],
];
const START = `wget -O docker-compose.yaml ${GITHUB}/releases/latest/download/docker-compose.yaml
mkdir config
wget -O ./config/config.toml ${GITHUB}/releases/latest/download/config.example.toml
# edit config/config.toml, for more help see the documentation
docker compose up -d`;
const home = () => web('MiraMedia', `<a class="skip" href="#main">Skip to content</a>
<header class="hm-bar"><a class="dx-brand" href="home.html">${mark()}<span>MiraMedia</span></a><nav aria-label="Site"><a href="#features">Features</a><a href="#start">Quick Start</a><a href="docs-home.html">Docs</a></nav>${btn('GitHub', { v: 'outline', href: GITHUB, size: 'sm' })}</header>
<main id="main" class="hm">
<section class="hm-hero"><p class="hm-eyebrow">${badge(`Version ${VERSION}`, 'line')}</p><h1>Modern management system for your media library</h1><p class="hm-lead">MiraMedia is the modern, easy-to-use successor to the fragmented “Arr” stack. Manage, discover, and automate your TV and movie collection in a single, simple interface.</p><div class="line hm-cta">${btn('Read the docs', { size: 'lg', end: 'arrow-right', href: 'docs-home.html' })}${btn('View on GitHub', { v: 'outline', size: 'lg', href: GITHUB })}</div>
<div class="hm-shot">${dashboardShot()}</div></section>
<section class="hm-zero"><h2>Works out of the box with zero external services.</h2><p>The native metadata provider, indexer, download client, and subtitle search are all enabled by default. No Prowlarr, qBittorrent, Sonarr/Radarr, or API keys required to get started. Plug in external services later if you want them.</p></section>
<section id="features" class="hm-sec"><h2>Key features</h2><ul class="hm-grid">${GROUPS.map(([t, items, name]) => `<li class="card hm-card"><div class="card-b">${icon(name)}<h3>${t}</h3><ul>${items.map((i) => `<li>${i}</li>`).join('')}</ul></div></li>`).join('')}</ul></section>
<section id="start" class="hm-sec hm-start"><div><h2>Quick Start</h2><p class="muted">Download the compose file and the example config, edit the config, and start the stack with Docker Compose.</p><p>${btn('View the docs for installation instructions and more', { v: 'link', href: 'docs-guide.html' })}</p></div><pre tabindex="0"><code>${START}</code></pre></section>
</main>
<footer class="hm-foot"><span>Distributed under the AGPL 3.0.</span><nav aria-label="Links"><a href="docs-home.html">Docs</a><a href="${GITHUB}">GitHub</a><a href="${GITHUB}/issues/new?labels=bug&amp;template=bug_report.md">Report Bug</a><a href="${GITHUB}/issues/new?template=feature_request.md">Request Feature</a></nav></footer>`);

export default {
  home,
  'docs-home': () => docs({ title: 'Introduction', active: 'docs-home', toc: ['Core capabilities', 'Where to next'], article: homeArticle }),
  'docs-guide': () => docs({ title: 'Downloads & Imports', active: 'docs-guide', toc: GUIDE_TOC, tocLabel: 'Download → link → import', article: guideArticle }),
  'docs-search': () => docs({ title: 'Docs, search', active: 'docs-home', toc: ['Core capabilities', 'Where to next'], tocLabel: 'Introduction', article: homeArticle, over: searchOver }),
  'api-reference': () => web('API reference', `<a class="skip" href="#main">Skip to content</a><div class="dx dx-api">${bar}${side('api-reference')}<div class="dx-wrap"><main id="main" class="api">${apiSide}${apiMain}</main></div></div>`),
};
