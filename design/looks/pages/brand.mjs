// Brand sheets: logo, icons, colours and type, components. Styles: css/surfaces.css (Brand sheets).
import {
  badge, bulk, btn, card, check, code, dialog, empty, facts, field, fields, hero, icon, input, list, mark, mediaGrid, menu, more, note, pager, posterCard,
  progress, section, select, sheet, sideTabs, stat, stats, switchRow, textarea, toast, toggle, toolbar, two, userCard,
} from '../parts.mjs';
import { circus, general, phantom, train } from '../library.mjs';

const sheet0 = (title, intro, ...blocks) => ({ title, area: 'brand', body: `<main id="main" class="x-sheet"><header><h1>${title}</h1><p class="x-note">${intro}</p></header>${blocks.join('')}</main>` });
const block = (title, note, body) => `<section><h2>${title}</h2>${note ? `<p class="x-note">${note}</p>` : ''}${body}</section>`;
const tile = (stage, name, text, { inv = false, cls = '' } = {}) => `<figure class="x-tile"><div class="x-stage${inv ? ' is-inv' : ''} ${cls}">${stage}</div><figcaption><b>${name}</b>${text}</figcaption></figure>`;
const px = (s) => `<span class="x-px" style="--s:${s}px">${mark()}</span>`;
const lockup = (cls = '') => `<span class="x-lockup ${cls}">${mark()}MiraMedia</span>`;
const tiles = (list, cls = '') => `<div class="x-tiles ${cls}">${list.join('')}</div>`;

/* ---------- Logo ---------- */
const SIZES = [16, 24, 32, 48];
const WRONG = [
  ['is-stretch', 'Stretched', 'Keep the proportions.'], ['is-turn', 'Turned', 'Keep the mark upright.'], ['is-colour', 'Another colour', 'Use the text colour, or its opposite on dark.'],
  ['is-shadow', 'With a shadow', 'Add no effects.'], ['is-outline', 'Drawn as an outline', 'The mark is a solid shape.'], ['is-tight', 'Without clear space', 'Leave half the mark height free on every side.'],
];
const logo = () => sheet0('Logo', 'One mark in one colour. It takes the text colour: dark on a light page and light on a dark page.',
  block('Mark and name', 'The name is set in the title font, bold. Use the mark alone where the name is next to it already, for example in a header or an app icon.', tiles([
    tile(px(120), 'Mark', 'The shape of the product: an open page with a notched top edge.'),
    tile(lockup(), 'Mark with name', 'The default logo. The mark is as tall as the capitals plus a little.'),
  ], 'x-tiles-2')),
  block('One colour', 'There is no second colour. On a light ground the mark is dark. On a dark ground it is light.', `${tiles([
    tile(lockup(), 'Ink on the ground', 'The text colour on the page ground.'),
    tile(lockup(), 'Ground on the ink', 'The page ground on the text colour.', { inv: true }),
  ], 'x-tiles-2')}${tiles([    tile(px(96), 'Mark, ink on the ground', 'For small or square places.'),
    tile(px(96), 'Mark, ground on the ink', 'For small or square places.', { inv: true }),
  ])}`),
  block('Clear space', 'Keep half the height of the mark free on every side. Nothing else may enter this area.',
    tiles([tile(`<div class="x-space">${mark()}<i class="t">x</i><i class="b">x</i><i class="l">x</i><i class="r">x</i></div>`, 'x = half the mark height', 'The dashed line is the edge of the clear space.')])),
  block('Smallest size', 'The mark stays clear down to 16 px. Below that, use the icon on a plain ground. Set the name at 12 px or larger.', tiles([
    tile(`<div class="x-sizes">${SIZES.map((s) => `<figure>${px(s)}<span>${s} px</span></figure>`).join('')}</div>`, 'Mark, ink on the ground', 'Real pixels.', ),
    tile(`<div class="x-sizes">${SIZES.map((s) => `<figure>${px(s)}<span>${s} px</span></figure>`).join('')}</div>`, 'Mark, ground on the ink', 'Real pixels.', { inv: true }),
  ], 'x-tiles-2')),
  block('Wrong uses', 'Do not change the mark.', `<div class="x-wrong">${tiles(WRONG.map(([cls, name, text]) => tile(mark(cls), `${badge('Do not', 'danger', 'x')} ${name}`, text)), '')}</div>`));

/* ---------- Icons ---------- */
const others = [['clock', 'Clock'], ['file-text', 'Notes'], ['image', 'Photos'], ['folder', 'Files'], ['calendar', 'Calendar'], ['mail', 'Mail'], ['globe', 'Browser']];
const icons = () => sheet0('App icons and favicon', 'The icon is the mark on a plain ground. The favicon is the mark alone, in the text colour.',
  block('Favicon', 'Browsers show 16 and 32 px. The second tile shows the mark four times larger.', tiles([
    tile(`<div class="x-rowflex">${px(16)}${px(32)}</div>`, 'Favicon 16 and 32', 'Real pixels. File: web/src/app/favicon.ico.'),
    tile(`<div class="x-rowflex">${px(64)}${px(128)}</div>`, 'Enlarged', 'The same mark at 64 and 128 px.'),
    tile(`<img src="/product/logo.svg" alt="MiraMedia logo" width="120" height="120">`, 'logo.svg', 'File: web/public/logo.svg. It is black on light and white on dark, by the colour scheme of the system.'),
  ])),
  block('Home screen and app icons', 'The icon fills the whole square. The system rounds the corners.', tiles([
    tile(`<img src="/product/apple-touch-icon.png" alt="Apple touch icon" width="180" height="180">`, 'Apple touch icon, 180', 'File: web/public/apple-touch-icon.png.'),
    tile(`<div class="x-icon" style="--s:192px">${mark()}</div>`, 'PWA icon, 192', 'Android home screen.'),
    tile(`<div class="x-icon" style="--s:512px">${mark()}</div>`, 'PWA icon, 512', 'Install dialog and splash screen.'),
    tile(`<div class="x-icon x-mask" style="--s:256px">${mark()}</div>`, 'Maskable, 512', 'The mark stays inside the dashed circle: 80 % of the width. The system may cut the rest.'),
  ], 'x-tiles-2')),
  block('In use', '', tiles([
    tile(`<div class="x-homescreen"><span><i class="x-icon x-icon-round">${mark()}</i>MiraMedia</span>${others.map(([i, l]) => `<span><i class="x-icon x-icon-round is-other">${icon(i)}</i>${l}</span>`).join('')}</div>`, 'Phone home screen', 'The icon next to others.'),
    tile(`<div class="x-browser"><div class="x-tabs"><span class="is-on">${mark()}<span>MiraMedia</span></span><span>${icon('book-open')}<span>Documentation</span></span></div><p class="x-addr">media.example.org/web/dashboard</p></div>`, 'Browser tab', 'The favicon at 16 px, left of the title.'),
  ], 'x-tiles-2')));

/* ---------- Colours and type ---------- */
const TOKENS = [
  ['Surfaces', ['background', 'foreground', 'card', 'card-foreground', 'popover', 'popover-foreground', 'muted', 'muted-foreground', 'secondary', 'secondary-foreground', 'accent', 'accent-foreground']],
  ['Actions and lines', ['primary', 'primary-foreground', 'border', 'input', 'ring']],
  ['Status', ['destructive', 'destructive-foreground', 'danger-ink', 'ok', 'warn']],
  ['Charts', ['chart-1', 'chart-2', 'chart-3', 'chart-4', 'chart-5']],
  ['Sidebar', ['sidebar', 'sidebar-foreground', 'sidebar-primary', 'sidebar-primary-foreground', 'sidebar-accent', 'sidebar-accent-foreground', 'sidebar-border', 'sidebar-ring']],
];
const swatch = (t) => `<div class="x-sw"><i data-hex style="--c:var(--${t})"></i><b>--${t}</b><small></small></div>`;
const KNOBS = [['--r-card', 'Cards'], ['--r-ctl', 'Buttons and fields'], ['--r-poster', 'Posters'], ['--r-badge', 'Badges']];
const SCALE = [
  ['Display', '36 / 600', 'x-d', 'Your library, in one place'], ['Page title', '24 / 600', 'x-h', 'Trending Movies'], ['Stat value', '30 / 800', 'x-n', '004'],
  ['Card title', '16 / 500', 'x-c', 'Torrents in progress'], ['Body', '14 / 400', '', 'Importing The Great Train Robbery (1903) from the download folder.'],
  ['Small', '12 / 400', 'x-s', 'Showing 1–5 of 5'], ['Mono', '12, Geist Mono', 'x-m', 'The.Great.Train.Robbery.1903.480p.mkv'],
];
const colours = () => sheet0('Colours and type', 'Every colour is a token of the app. A look changes the tokens, and every page follows. Values show for the current theme.',
  ...TOKENS.map(([title, list]) => block(title, '', `<div class="x-swatches">${list.map(swatch).join('')}</div>`)),
  block('Shape', 'Corners and spacing come from knobs, so a look can make the product sharper or rounder.', `<div class="x-swatches">${KNOBS.map(([k, l]) => `<div class="x-sw"><i class="x-corner" style="--k:var(${k})"></i><b>${k}</b><small>${l}</small></div>`).join('')}</div>`),
  block('Type', 'Geist for text and titles. Geist Mono for file names, numbers in tables and code.', `<div class="x-scale">${SCALE.map(([n, s, c, t]) => `<div><small>${n}<br>${s}</small><p class="${c}">${t}</p></div>`).join('')}<div><small>Weights<br>Geist</small><p class="x-w"><span>Aa 400</span><span>Aa 500</span><span>Aa 600</span><span>Aa 700</span><span>Aa 800</span></p></div></div>`));

/* ---------- Components ---------- */
const part = (name, file, ...rows) => `<div class="x-part"><h3>${name}<small>${file}</small></h3><div>${rows.join('')}</div></div>`;
const row = (...items) => `<div class="line">${items.join('')}</div>`;
const cap = (t) => `<p class="x-cap">${t}</p>`;
const PARTS = [
  part('btn', 'ui/button.tsx', row(btn('Primary'), btn('Outline', { v: 'outline' }), btn('Secondary', { v: 'secondary' }), btn('Ghost', { v: 'ghost' }), btn('Danger', { v: 'danger' }), btn('Link', { v: 'link' })), row(btn('With icon', { icon: 'plus' }), btn('Small', { size: 'sm' }), btn('Large', { size: 'lg' }), btn('Icon only', { icon: 'search', only: true, v: 'outline' }), btn('Disabled', { off: true }))),
  part('more', 'The three-dot menu', row(more())),
  part('badge', 'ui/badge.tsx, status-pill.tsx, type-pill.tsx', row(badge('Downloading'), badge('Finished', 'solid'), badge('1080p', 'line'), badge('Failed', 'danger', 'octagon-alert'), badge('Imported', 'ok', 'circle-check'))),
  part('check, toggle', 'ui/checkbox.tsx, ui/switch.tsx', row(check('Off'), check('On', true), toggle('Off'), toggle('On', true), toggle('Disabled', true, true))),
  part('input, select, textarea', 'ui/input.tsx, ui/select.tsx, ui/textarea.tsx', fields([input({ placeholder: 'Search…' }), input({ value: 'demo@film.test', label: 'Email' }), input({ value: 'Disabled', off: true, label: 'Disabled' }), select('Movies', { label: 'Type' }), select('Choose a library', { muted: true, label: 'Library' }), textarea({ placeholder: 'Notes', rows: 2 })], 3)),
  part('field, fields', 'A label, one control and a hint', fields([field('Email', input({ value: 'alex@film.test', label: 'Email' }), 'We send the reset link here.'), field('Library', select('Movies', { label: 'Library' }))])),
  part('switchRow', 'A switch with a title and a description', switchRow('Notify on new versions', 'Send a message when an update is available.', true), switchRow('Library prune', 'Off by default. A preview deletes nothing.', false)),
  part('progress, code', 'ui/progress.tsx', progress(35, 'Download'), progress(72, 'Import'), row(code('The.General.1926.720p.mkv'))),
  part('card, stat, stats, section', 'ui/card.tsx, stats/card.tsx', stats([stat('Shows', '003', 'Total tracked shows'), stat('Movies', '004', 'Total tracked movies'), stat('Requests', '002', 'Pending media requests'), stat('Torrents', '003', 'Active torrents/NZBs')]), card({ title: 'Card title', desc: 'One line that says what the card holds.', action: btn('Action', { v: 'outline', size: 'sm' }), body: ['<p>The body of the card.</p>'], foot: ['A footer with a note'] }), section('Section title', ['<p class="muted">The content of a section.</p>'], btn('See all', { v: 'ghost', size: 'sm' }))),
  part('empty', 'The state without content', empty('Add a movie or import files to start your library.', { icon: 'clapperboard', title: 'No movies yet', action: btn('Add a movie', { icon: 'plus' }) })),
  part('note', 'ui/alert.tsx', ...['info', 'warn', 'danger', 'ok'].map((v) => note(`The ${v} message.`, { v, title: v[0].toUpperCase() + v.slice(1) }))),
  part('facts', 'Key and value pairs', facts([['Quality', '1080p'], ['Size', '2.4 GB'], ['Added', 'Today']])),
  part('sideTabs', 'section-tabs.tsx', sideTabs([['General', 'set-general'], ['Updates', 'set-updates'], ['Metadata', 'set-metadata']], 'General', ['<p class="muted">Content beside the tabs.</p>'])),
  part('poster, posterCard, mediaGrid', 'add-media-card.tsx, virtual-media-grid.tsx', mediaGrid([posterCard(general), posterCard(phantom, { action: 'Add', v: 'primary' }), posterCard(circus, { action: '', over: `<span class="media-play">${icon('play')}</span>` }), posterCard(train, { action: '' })]), cap('A poster alone is a part too. The grid has 2 to 5 columns.')),
  part('hero', 'media-detail-hero.tsx', hero({ m: train, badges: [badge('Movie', 'line'), badge('480p', 'line')], text: train.overview, tags: train.genres, meta: '1903 · 0h 13m', cast: train.cast, actions: [btn('Play', { icon: 'play' }), btn('Search', { v: 'outline', icon: 'search' })] })),
  part('toolbar', 'data-list-toolbar.tsx', toolbar('Search or filter…', { filters: [btn('Status', { v: 'outline', icon: 'layers' })], primary: btn('Add', { icon: 'plus' }) })),
  part('bulk', 'data-list-bulk-bar.tsx', bulk('Select all 5', [btn('Pause', { v: 'secondary', size: 'sm' }), btn('Delete', { v: 'danger', size: 'sm' })]), bulk('2 selected', [btn('Pause', { v: 'secondary', size: 'sm' }), btn('Delete', { v: 'danger', size: 'sm' })], { picked: true })),
  part('list, two, pager', 'data-list.tsx, data-list-pagination.tsx', list({ label: 'Example', cols: [{ label: 'Title', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Quality', w: '90px' }, { label: 'Status', w: '110px', m: 'status' }], rows: [{ cells: [two('The General (1926)', 'The General 1926 720p'), badge('720p', 'line'), badge('Downloading')], actions: [more()] }, { cells: [two('The Circus (1928)', 'The Circus 1928 1080p'), badge('1080p', 'line'), badge('Finished', 'solid')], actions: [more()] }] }), pager(2)),
  part('dialog', 'responsive-dialog.tsx', dialog({ title: 'Rename a title', desc: 'The files keep their names on disk.', body: [field('Title', input({ value: circus.name, label: 'Title' }))], foot: [btn('Cancel', { v: 'outline' }), btn('Save')], w: 420 })),
  part('sheet', 'ui/sheet.tsx', sheet({ title: 'Filters', desc: 'Narrow the list.', body: [field('Status', select('All', { label: 'Status' }))], foot: [btn('Apply')] })),
  part('menu', 'ui/dropdown-menu.tsx', menu([['pencil', 'Edit'], ['copy', 'Copy link', { note: 'Ctrl C' }], ['eye', 'Visible', { on: true }], '-', ['trash-2', 'Delete', { danger: true }]], { head: `Actions` })),
  part('toast', 'ui/sonner.tsx', toast('Saved.'), toast('The search failed.', 'octagon-alert')),
  part('shell, userCard, mark', 'app-sidebar.tsx, dashboard-header.tsx, mobile-tab-bar.tsx, logo.tsx', row(`<span class="line">${userCard()}</span>`, px(40)), cap('The frame of the app is on every app page, for example <a href="dashboard.html"><u>Dashboard</u></a>.')),
];
const components = () => sheet0('Components', 'Every part of the app once, in its states. A page uses only these parts, so a look restyles all of them.', `<div class="x-parts">${PARTS.join('')}</div>`);

export default { logo, icons, colours, components };
