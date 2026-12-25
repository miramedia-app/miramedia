// Requests, torrents, imports, encodes, notifications.
import { circus, cross, elaine, general, houdini, pauline, phantom, raider, train, world } from '../library.mjs';
import { badge, btn, bulk, dialog, field, icon, input, list, menu, more, pager, progress, select, textarea, toolbar, two } from '../parts.mjs';

export const wide = (html) => `<span class="wide-only">${html}</span>`;
export const touch = (html) => `<span class="touch-only">${html}</span>`;
export const VIEWS = btn('Views', { v: 'outline', icon: 'bookmark' });
export const sep = '<i class="toolbar-sep"></i>';
const status = (label) => badge(label, ['Pending', 'Downloading', 'Running'].includes(label) ? 'soft' : 'solid');
const strong = (text) => `<span class="name">${text}</span>`;
const cancel = (v = 'outline') => btn('Cancel', { v });
const bulkBtn = (label, glyph, v = 'secondary') => btn(label, { v, icon: glyph, size: 'sm' });

/** data-list-toolbar.tsx with controls before the search box (requests) or without the Select button (logs). */
export const bar = (placeholder, { pre = [], filters = [], count = filters.length, pick = true, actions = [], primary = '' } = {}) => `<div class="toolbar">${pre.join('')}<label class="search">${icon('search')}<input class="input" type="search" placeholder="${placeholder}" aria-label="${placeholder}"></label><div class="toolbar-f">${filters.join('')}</div><button type="button" class="btn btn-outline toolbar-one">${icon('sliders-horizontal')}Filters${count ? ` <b class="count">${count}</b>` : ''}</button><span class="grow"></span>${pick ? btn('Select', { v: 'outline', icon: 'list-checks', only: true, cls: 'toolbar-one' }) : ''}${actions.join('')}${primary}</div>`;

/* ---------- Requests ---------- */
const REQUESTS = [
  ['Pending', [[cross, 'Show', '1080p', 'alex', '10/1/2026', 'For film night'], [pauline, 'Show', '720p', 'sam', '10/1/2026', 'All chapters']]],
  ['Approved', [[phantom, 'Movie', 'Default', 'casey', '10/1/2026', '']]],
  ['Downloading', [[world, 'Movie', '1080p', 'alex', '10/1/2026', ''], [general, 'Movie', '720p', 'sam', '10/1/2026', '']]],
  ['Downloaded', [[circus, 'Movie', '1080p', 'casey', '9/30/2026', '']]],
];
const request = (state) => ([m, kind, quality, user, date, note]) => ({
  cells: [
    m === cross ? `${strong(m.name)} <span class="tiny">Season 1</span>` : strong(m.name), badge(kind, 'line'), badge(quality, 'line'),
    `${wide(`<span class="tiny">${user}@film.test</span>`)}${touch(`Requested by ${user}@film.test${note ? ` · “${note}”` : ''}`)}`,
    `<span class="tiny">${date}</span>`, `<span class="tiny">${note}</span>`, status(state),
  ],
  actions: [...(state === 'Pending' ? [btn('Approve', { v: 'ghost', icon: 'check', only: true, size: 'sm' }), btn('Reject', { v: 'ghost', icon: 'x', only: true, size: 'sm' })] : []), more()],
});
const requests = () => [
  bar('Search titles on this page', {
    pre: [select('all', { label: 'Status for the full list' }), select('all', { label: 'Type for the full list' })],
    filters: [btn('Newest on this page', { v: 'outline', icon: 'arrow-up-down' }), btn('Status (this page)', { v: 'outline', icon: 'layers' }), VIEWS], count: 2,
  }),
  bulk('Select all 6', [bulkBtn('Approve', 'check'), bulkBtn('Reject', 'x'), bulkBtn('Delete', 'trash-2', 'danger')]),
  list({
    label: 'Requests', actionsW: '96px',
    cols: [{ label: 'Title', w: 'minmax(0,1.7fr)', m: 'title' }, { label: 'Type', w: '80px' }, { label: 'Quality', w: '96px' }, { label: 'Requested by', w: 'minmax(0,1.3fr)', m: 'subtitle' }, { label: 'Created', w: '108px' }, { label: 'Note', w: 'minmax(0,1.4fr)', m: 'hidden' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: REQUESTS.map(([label, rows]) => ({ label, rows: rows.map(request(label)) })),
  }),
  pager(6, 6, 100),
];

/* ---------- Torrents ---------- */
const DOWNLOADS = [
  [elaine, 'The Exploits of Elaine 1914 S01E07 720p', 'Show', ['S01', 'E07'], '720p', 14, '681.0 KB/s', '6S / 1P'],
  [general, 'The General 1926 720p', 'Movie', [], '720p', 39, '1.8 MB/s', '9S / 4P'],
  [world, 'The Lost World 1925 1080p', 'Movie', [], '1080p', 72, '2.7 MB/s', '13S / 3P'],
];
const FINISHED = [[circus, '1080p'], [train, '480p']];
const title = (m) => `${m.name} (${m.year})`;
const down = ([m, file, kind, ep, q, pct, speed, peers], picked) => ({
  picked,
  cells: [two(title(m), file), badge(kind, 'line'), ep.map((e) => badge(e, 'line')).join(''), badge(q, 'line'), `<div class="meter">${progress(pct)}<p><span>${speed}</span><span>${peers}</span><span>${pct}%</span></p></div>`, status('Downloading')],
  actions: [btn('Pause', { v: 'ghost', icon: 'pause', only: true, size: 'sm' }), btn('Retry', { v: 'ghost', icon: 'rotate-ccw', only: true, size: 'sm' }), more()],
});
const done = ([m, q]) => ({ cells: [two(title(m), `${m.name} ${m.year} ${q}`), badge('Movie', 'line'), '', badge(q, 'line'), `${badge('1/1', 'line')} <span class="tiny">imported</span>`, status('Finished')], actions: [more()] });
const torrents = ({ picked = 0 } = {}) => [
  toolbar('Search or filter torrents…', { filters: [btn('Title A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Status', { v: 'outline', icon: 'layers' }), VIEWS], actions: [sep], primary: btn('Add Torrent', { icon: 'plus', href: 'add-torrent.html' }) }),
  bulk(picked ? `${picked} selected` : 'Select all 5', [bulkBtn('Pause', 'pause'), bulkBtn('Resume', 'play'), bulkBtn('Delete', 'trash-2', 'danger')], { picked: !!picked }),
  list({
    label: 'Torrents',
    cols: [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Type', w: '80px' }, { label: 'S / E', w: '120px' }, { label: 'Quality', w: '90px' }, { label: 'Progress', w: 'minmax(160px,1.3fr)', m: 'wide' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: [{ label: 'Downloading', rows: DOWNLOADS.map((d, i) => down(d, i < picked)) }, { label: 'Finished', rows: FINISHED.map(done) }],
  }),
  pager(5),
];

const addTorrent = () => dialog({
  title: 'Add Torrent', desc: 'Paste a magnet link or upload a .torrent file to add a torrent manually.', w: 600,
  body: [
    field(`<span class="lab">${icon('link')}Magnet Link</span>`, textarea({ placeholder: 'magnet:?xt=urn:btih:...', label: 'Magnet Link', rows: 3 })),
    '<p class="or"><span>OR</span></p>',
    field(`<span class="lab">${icon('upload')}.torrent File</span>`, input({ type: 'file', label: '.torrent File' })),
  ],
  foot: [cancel('secondary'), btn('Parse Torrent', { off: true })],
});

const manualMap = () => {
  const target = 'S01E07 — The Double Trap';
  const files = [
    ['file-video', 'The.Exploits.of.Elaine.1914.S01E07.720p.mkv', '1.4 GiB', ['S01E07', '720p'], target],
    ['file-text', 'The.Exploits.of.Elaine.1914.S01E07.720p.en.srt', '62.4 KiB', ['S01E07'], 'Skip'],
    ['file-video', 'Sample/sample.mkv', '38.1 MiB', ['720p'], 'Skip'],
    ['', 'info.nfo', '1.2 KiB', [], 'Skip'],
  ];
  const row = ([name, file, size, found, to]) => `<div class="map-r"><span class="map-f mono">${name ? icon(name) : ''}<span>${file}</span></span><span class="num">${touch('Size: ')}${size}</span><span class="chips">${found.map((b) => badge(b, 'line')).join('')}</span>${select(to, { label: 'Target' })}${input({ placeholder: 'Variant (none)', label: 'Variant' })}</div>`;
  return dialog({
    title: 'Manually map files', desc: 'Assign each torrent file (The Exploits of Elaine 1914 S01E07 720p) to an episode or movie. Skipped files stay on disk untouched.', w: 1152,
    body: [
      `<div class="map"><div class="map-r map-h"><span>File</span><span>Size</span><span>Detected</span><span>Target</span><span>Variant</span></div>${files.map(row).join('')}</div>`,
      '<p class="tiny">Tip: assigning two files to the same target uses the variant to distinguish them (e.g. <code>director-cut</code>).</p>',
    ],
    foot: [cancel('secondary'), btn('Apply mapping')],
  });
};

/* ---------- Imports ---------- */
const IMPORTS = [[train, 100], [circus, 98], [houdini, 95], [raider, 93], [elaine, 84]];
const importRow = ([m, pct]) => ({
  cells: [btn('Expand row', { v: 'ghost', icon: 'chevron-right', only: true, size: 'sm' }), `<span class="mono">${title(m)}</span>`, `<button type="button" class="dest"><span>${title(m)}</span><b class="score">${pct}%</b></button>`, badge('Scan', 'line'), '—', status('Pending')],
  actions: [btn('Import', { v: 'secondary', size: 'sm' }), more()],
});
const imports = () => [
  toolbar('Search or filter imports…', { filters: [btn('Status', { v: 'outline', icon: 'layers' }), VIEWS], actions: [sep, btn('Scan', { v: 'outline', icon: 'scan-line' }), btn('Refresh', { v: 'outline', icon: 'refresh-cw' })] }),
  bulk('Select all 5', [bulkBtn('Import', 'folder-input'), bulkBtn('Retry', 'rotate-ccw')]),
  list({
    label: 'Imports',
    cols: [{ label: '', w: '28px', m: 'hidden' }, { label: 'Source', w: 'minmax(0,1.3fr)', m: 'subtitle' }, { label: 'Destination', w: 'minmax(0,1.3fr)', m: 'title' }, { label: 'Type', w: '100px' }, { label: 'Progress', w: '92px', m: 'hidden' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: [{ label: 'Review', rows: IMPORTS.map(importRow) }],
  }),
  pager(5),
];
const chooseDestination = () => dialog({
  title: 'Choose destination', desc: 'Pick a destination, then press Import on the row.',
  body: `<button type="button" class="dest is-block"><span>${title(train)} <small>Library</small></span><b class="score">100%</b></button>`,
});

/* ---------- Encodes ---------- */
const encode = (label, kind, state, result, pct) => ({
  cells: [two(label, '1.0 GB'), badge(kind, 'line'), pct ? `<div class="meter">${progress(pct, `Encode progress for ${label}`)}<p><span>1.4x</span><span>—</span><span>${pct}.0%</span></p></div>` : result ? badge('1.0 GB → 666 MB', 'line') : '', status(state)],
  actions: result ? [] : [btn('Cancel encode', { v: 'ghost', icon: 'ban', only: true, size: 'sm' })],
});
const encodes = () => [
  toolbar('Search or filter encodes…', { filters: [btn('Status', { v: 'outline', icon: 'layers' }), VIEWS], actions: [sep, btn('Scan', { v: 'outline', icon: 'scan-line' }), btn('Pause', { v: 'outline', icon: 'pause' })] }),
  bulk('Select page', [bulkBtn('Retry', 'rotate-ccw'), bulkBtn('Cancel', 'ban', 'danger')]),
  list({
    label: 'Encodes',
    cols: [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Type', w: '90px' }, { label: 'Progress', w: 'minmax(160px,1.3fr)', m: 'wide' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: [
      { label: 'Active', rows: [encode(title(circus), 'Movie', 'Running', false, 42), ...[[elaine, 'S01E05'], [houdini, 'S01E01'], [raider, 'S01E04']].map(([m, ep]) => encode(`${m.name} ${ep}`, 'Episode', 'Pending'))] },
      { label: 'History', rows: [encode(title(train), 'Movie', 'Completed', true), encode(`${elaine.name} S01E02`, 'Episode', 'Completed', true)] },
    ],
  }),
  pager(6),
];

/* ---------- Notifications ---------- */
const NOTES = [
  ['Unread', [[`Request complete: ${title(circus)} is ready to watch.`, 'Requests · 10/1/2026, 5:55:00 PM'], [`Request approved: ${title(phantom)} was approved.`, 'Requests · 10/1/2026, 4:53:00 PM']]],
  ['Read', [[`${elaine.name} S01E06 was imported.`, 'Library · 10/1/2026, 3:15:00 PM'], [`Request complete: ${title(train)} is ready to watch.`, 'Requests · 9/30/2026, 9:38:00 PM']]],
];
const note = (state) => ([text, date]) => ({
  cells: [`<span class="msg${state === 'Read' ? ' is-read' : ''}"><i class="dot"></i><span class="two"><b>${text}</b><small>${date}</small></span></span>`],
  actions: [state === 'Read' ? btn('Mark as unread', { v: 'ghost', icon: 'undo-2', only: true, size: 'sm' }) : btn('Mark as read', { v: 'ghost', icon: 'check', only: true, size: 'sm' })],
});
const notifications = () => [
  toolbar('Search or filter notifications…', { filters: [btn('Status', { v: 'outline', icon: 'layers' }), btn('Category', { v: 'outline', icon: 'layers' })], primary: btn('Mark all read', { icon: 'check-check' }) }),
  bulk('Select all 4', [bulkBtn('Mark read', 'check'), bulkBtn('Mark unread', 'undo-2'), bulkBtn('Delete', 'trash-2')]),
  list({ label: 'Notifications', cols: [{ label: 'Message', w: 'minmax(0,1fr)', m: 'title' }], groups: NOTES.map(([label, rows]) => ({ label, rows: rows.map(note(label)) })) }),
  pager(4),
];

const page = (titleText, nav, last, body, over = '') => ({ title: titleText, nav, crumbs: [['Dashboard', 'dashboard'], [last]], body, over });

/* ---------- Saved views ---------- */
const savedViews = () => menu([
  ['bookmark', 'Default'], ['bookmark', 'Active downloads', { on: true }], ['bookmark', 'Finished'],
  '-', ['plus', 'Save current view…'], ['pencil', 'Rename “Active downloads”'], ['trash-2', 'Delete “Active downloads”', { danger: true }],
], { head: 'Saved views' }).replace('class="menu"', 'class="menu pl-views"');

export default {
  requests: () => page('Requests', 'requests', 'Requests', requests()),
  torrents: () => page('Torrents', 'torrents', 'Torrents', torrents()),
  'saved-views': () => page('Torrents', 'torrents', 'Torrents', torrents(), savedViews()),
  'torrents-selected': () => page('Torrents', 'torrents', 'Torrents', torrents({ picked: 2 })),
  'add-torrent': () => page('Torrents', 'torrents', 'Torrents', torrents(), addTorrent()),
  'manual-map': () => page('Torrents', 'torrents', 'Torrents', torrents(), manualMap()),
  imports: () => page('Imports', 'imports', 'Imports', imports()),
  'choose-destination': () => page('Imports', 'imports', 'Imports', imports(), chooseDestination()),
  encodes: () => page('Encodes', 'encodes', 'Encodes', encodes()),
  notifications: () => page('Notifications', '', 'Notifications', notifications()),
};
