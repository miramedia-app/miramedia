// Pages about mirrors, flagged releases, and Usenet. A new planned page (a FUT-… item of specs/) can start here.
import { badge, btn, card, code, dialog, field, fields, input, list, note, toggle } from '../parts.mjs';
import { movieBody } from './library.mjs';
import system from './system.mjs';

const crumbs = (...rest) => [['Dashboard', 'dashboard'], ...rest];
const app = (title, nav, trail, body, rest = {}) => ({ title, nav, crumbs: crumbs(...trail), body, ...rest });
const cancel = btn('Cancel', { v: 'outline' });
const small = (label, name, off = false) => btn(label, { v: 'ghost', icon: name, only: true, size: 'sm', off });
const tiny = (text) => `<p class="tiny">${text}</p>`;

/* ---------- Mirror health ---------- */
const MIRRORS = [['archive.example.org', true, true, true, 0], ['mirror-1.archive.example.org', false, true, true, 4], ['mirror-2.archive.example.org', false, true, false, 1]];
const mirrorRow = ([host, active, on, builtIn, fails], i) => {
  const mark = fails ? `<span title="Last failure 10/1/2026, 5:41:00 PM">${badge(`Failing ×${fails}`, fails >= 3 ? 'danger' : 'soft', 'triangle-alert')}</span>` : '';
  return `<div class="mirror pl-mirror"><span class="mirror-move">${small('Move up', 'chevron-up', !i)}${small('Move down', 'chevron-down', i === MIRRORS.length - 1)}</span><button type="button" class="mirror-url${active ? ' is-active' : ''}"><span>https://${host}</span></button>${mark}${builtIn ? badge('Built-in') : ''}${active ? badge('Active', 'solid') : toggle(on ? 'Disable mirror' : 'Enable mirror', on)}${small('Delete mirror', 'x', active || builtIn)}</div>`;
};
const mirrorHealth = () => dialog({
  title: 'Manage Mirrors — Archive', desc: 'Reorder, enable, or disable mirrors. Only enabled mirrors are searched, in this order. The active mirror is tried first. Built-in mirrors can be disabled but not deleted.', w: 560,
  body: [
    ...MIRRORS.map(mirrorRow),
    `<div class="line nowrap">${input({ placeholder: 'https://mirror.example.com', label: 'New mirror' })}${btn('Add', { v: 'outline', icon: 'plus', off: true })}</div>`,
    note('After 3 failures in a row, a mirror is tried last for 300 seconds. It is never skipped. The marks show only what this server process has seen since it started. A restart clears them.', { v: 'warn', icon: 'info', title: 'Marks are local to this process' }),
  ],
  foot: [cancel, btn('Save')],
});

/* ---------- Release search: flagged title and Usenet ---------- */
const chips = (labels) => `<div class="chips">${labels.map((l) => btn(l, { v: 'outline', size: 'sm' })).join('')}</div>`;
const searchDialog = ({ top = [], rows, foot = [] }) => dialog({
  title: 'Download a Movie', desc: 'Search and download torrents for this movie.', w: 880,
  body: [
    ...top,
    card({ body: [
      '<p class="tiny">SEARCHING FOR</p><p class="two"><b>The Great Train Robbery</b></p>',
      fields([field('Quality', chips(['4K (UHD)', '1080p (Full HD)', '720p (HD)', 'SD'])), field('Codec', chips(['H.265 (HEVC)', 'H.264 (AVC)', 'AV1']))]),
      `<p class="line">${btn('Search', { v: 'outline', icon: 'search' })}<span class="tiny">${rows.length} results</span></p>`,
    ] }),
    list({ label: 'Results', select: false, cols: [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Quality', w: '80px', m: 'status' }, { label: 'Size', w: '80px' }, { label: 'Seed', w: '60px' }, { label: 'Score', w: '60px' }, { label: 'Indexer', w: '90px' }, { label: 'Action', w: '190px', end: true, m: 'wide' }], rows }),
    ...foot,
  ],
});
const release = (title, q, size, seed, score, action, sub = '') => ({ cells: [sub ? `${title}<small class="pl-sub">${sub}</small>` : title, badge(q, 'line'), size, seed, score, 'Archive', action] });
const download = btn('Download', { v: 'secondary', size: 'sm' });
const onMovie = (title, over) => app(title, 'movies', [['Movies', 'movies'], ['The Great Train Robbery']], movieBody(), { over });
const FLAGGED = 'The Great Train Robbery (1903) 1080p x264-CMD';
const flaggedConfirm = () => dialog({
  title: 'Release name flagged', desc: 'This release name looks like an executable payload. Download anyway?', w: 448,
  body: [
    `<p class="pl-name">${code(FLAGGED)}</p>`,
    tiny('MiraMedia still checks the files after the download starts. This choice applies to this download only.'),
  ],
  foot: [cancel, btn('Download anyway', { v: 'danger' })],
});
const why = (text) => `<span class="pl-act">${btn('Download', { v: 'secondary', size: 'sm', off: true })}<span class="pl-why">${text}</span></span>`;
const usenet = () => searchDialog({
  top: [note('Usenet results are listed, but they cannot be downloaded until SABnzbd is enabled.', { title: 'SABnzbd is not enabled', action: btn('Open Settings', { v: 'outline', size: 'sm', href: 'set-torrents.html' }) })],
  rows: [
    release('The Great Train Robbery (1903) 1080p H.264', '1080p', '0.50GB', 21, 310, download),
    release('The Great Train Robbery (1903) 1080p H.264', '1080p', '0.51GB', 'N/A', 300, why('Enable SABnzbd in Settings'), 'Usenet · 3 days old'),
    release('The Great Train Robbery (1903) 720p H.265', '720p', '0.27GB', 13, 220, download),
    release('The Great Train Robbery (1903) 720p H.264', '720p', '0.25GB', 'N/A', 190, why('Enable SABnzbd in Settings'), 'Usenet · 12 days old'),
  ],
  foot: [`<p class="pl-nzb">${btn('Upload .nzb', { v: 'outline', icon: 'upload', off: true })}<span class="tiny">An .nzb file can be up to 5 MiB. Needs SABnzbd.</span></p>`],
});

export default {
  'mirror-health': () => ({ ...system.mirrors(), over: mirrorHealth() }),
  'flagged-release': () => onMovie('Search releases', searchDialog({ rows: [release(FLAGGED, '1080p', '0.48GB', 17, 290, download), release('The Great Train Robbery (1903) 720p H.264', '720p', '0.26GB', 8, 210, download)] }) + flaggedConfirm()),
  usenet: () => onMovie('Search releases', usenet()),
};
