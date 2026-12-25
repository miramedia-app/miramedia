// The parts of the app as functions that return HTML. Each one mirrors a component in web/src/components (named in its comment).
// Pages use only these parts and the classes in css/app.css, so a skin can restyle everything in one place.
import { icon } from '../shared/icons.mjs';
import { VERSION } from './library.mjs';
export { icon };

const MARK = 'M248.172 116.73C248.914 116.73 249.326 116.709 249.409 116.668C331.4 77.44 412.175 38.6521 491.733 0.303792C492.185 0.0805863 492.685 -0.0225256 493.187 0.00411205C493.689 0.0307497 494.175 0.186266 494.602 0.456095C495.028 0.725924 495.38 1.10124 495.625 1.54688C495.869 1.99252 495.998 2.49391 496 3.00408V493.339C496 494.028 495.735 494.69 495.261 495.183C494.788 495.675 494.143 495.961 493.465 495.977C484.932 496.144 403.374 495.336 248.791 495.588C94.2074 495.839 11.1094 495.894 2.53516 495.768C1.85717 495.752 1.21239 495.467 0.738652 494.974C0.264914 494.481 -0.000192152 493.82 1.04496e-07 493.131V2.99902C0.00651557 2.49725 0.136279 2.00506 0.377518 1.56712C0.618758 1.12917 0.96384 0.759326 1.38146 0.491123C1.79908 0.222921 2.27603 0.064852 2.76903 0.0312557C3.26204 -0.0023406 3.7555 0.0895986 4.20466 0.298733C83.8871 38.354 164.821 77.6912 246.936 116.668C247.018 116.709 247.43 116.73 248.172 116.73Z';
/** logo.tsx. The mark takes the text colour. */
export const mark = (cls = '') => `<svg class="mark ${cls}" viewBox="0 0 496 496" role="img" aria-label="MiraMedia"><path fill="currentColor" d="${MARK}"/></svg>`;

export const esc = (s) => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const when = (cond, html) => (cond ? html : '');
const each = (list = []) => [list].flat().filter(Boolean).join('');

/* ---------- Controls ---------- */
/** ui/button.tsx. v: primary (default), outline, secondary, ghost, danger, link. size: sm, lg. `only` keeps the label for screen readers. `mini` does the same on touch. */
export const btn = (label, { v = 'primary', icon: name, end, size = '', href, only = false, mini = false, off = false, cls = '' } = {}) => {
  const inner = `${when(name, name && icon(name))}<span class="${only ? 'sr-only' : mini ? 'mini' : 'btn-t'}">${label}</span>${when(end, end && icon(end))}`;
  const attrs = `class="btn btn-${v}${size ? ` btn-${size}` : ''}${only ? ' btn-icon' : ''}${mini ? ' btn-mini' : ''} ${cls}"${only ? ` title="${esc(label)}"` : ''}`;
  return href ? `<a ${attrs} href="${href}">${inner}</a>` : `<button type="button" ${attrs}${off ? ' disabled' : ''}>${inner}</button>`;
};
/** The three-dot menu of a row or a page. */
export const more = (label = 'More actions') => btn(label, { v: 'ghost', icon: 'ellipsis-vertical', only: true, size: 'sm' });
/** ui/badge.tsx, status-pill.tsx, type-pill.tsx. v: solid (done), soft (in progress, default), line (type, quality), danger, ok. */
export const badge = (label, v = 'soft', name) => `<span class="badge badge-${v}">${when(name, name && icon(name))}${label}</span>`;
export const check = (label, on = false) => `<input class="check" type="checkbox" aria-label="${esc(label)}"${on ? ' checked' : ''}>`;
export const toggle = (label, on = false, off = false) => `<input class="switch" type="checkbox" role="switch" aria-label="${esc(label)}"${on ? ' checked' : ''}${off ? ' disabled' : ''}>`;
export const input = ({ value = '', placeholder = '', type = 'text', label = placeholder, id, off = false, cls = '' } = {}) => `<input class="input ${cls}" type="${type}"${id ? ` id="${id}"` : ` aria-label="${esc(label || 'Value')}"`} value="${esc(value)}" placeholder="${esc(placeholder)}"${off ? ' disabled' : ''}>`;
/** ui/select.tsx, closed. */
export const select = (value, { label = value, muted = false, off = false, id } = {}) => `<button type="button" class="input select${muted ? ' is-empty' : ''}"${id ? ` id="${id}"` : ` aria-label="${esc(label)}: ${esc(value)}"`}${off ? ' disabled' : ''}><span>${value}</span>${icon('chevron-down')}</button>`;
export const textarea = ({ value = '', placeholder = '', label = placeholder, rows = 4 } = {}) => `<textarea class="input area" rows="${rows}" aria-label="${esc(label)}" placeholder="${esc(placeholder)}">${esc(value)}</textarea>`;
/** A label, one control and a hint. wide: the field takes the full row of a .fields grid. */
export const field = (label, control, hint = '', { wide = false, aside = '' } = {}) => `<div class="field${wide ? ' wide' : ''}"><p class="field-l"><span>${label}</span>${aside}</p>${control}${when(hint, `<p class="hint">${hint}</p>`)}</div>`;
export const fields = (list, cols = 2) => `<div class="fields" style="--n:${cols}">${each(list)}</div>`;
/** A switch with a title and a description, inside its own box. */
export const switchRow = (title, hint, on = false, off = false) => `<div class="switch-row wide"><div><p class="switch-t">${title}</p>${when(hint, `<p class="hint">${hint}</p>`)}</div>${toggle(title, on, off)}</div>`;
export const progress = (pct, label = 'Progress') => `<div class="progress" role="progressbar" aria-label="${esc(label)}" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct}%"></i></div>`;
export const code = (text) => `<code>${text}</code>`;

/* ---------- Containers ---------- */
/** ui/card.tsx */
export const card = ({ title, desc, action, body, foot, cls = '' }) => `<section class="card ${cls}">${when(title, `<header class="card-h"><div><h2 class="card-t">${title}</h2>${when(desc, `<p class="muted">${desc}</p>`)}</div>${when(action, `<div class="card-a">${action}</div>`)}</header>`)}${when(body, `<div class="card-b">${each(body)}</div>`)}${when(foot, `<footer class="card-f">${each(foot)}</footer>`)}</section>`;
/** stats/card.tsx */
export const stat = (label, value, foot, href) => `<${href ? `a href="${href}"` : 'div'} class="card stat"><div class="card-b"><h2 class="stat-l">${label}</h2><p class="stat-v">${value}</p></div>${when(foot, `<p class="card-f">${foot}</p>`)}</${href ? 'a' : 'div'}>`;
export const stats = (list) => `<div class="stats">${each(list)}</div>`;
export const section = (title, body, action = '') => `<section class="section"><header class="section-h"><h2>${title}</h2>${action}</header>${each(body)}</section>`;
export const empty = (text, { icon: name, title, action } = {}) => `<div class="empty">${when(name, name && icon(name))}${when(title, `<p class="empty-t">${title}</p>`)}<p>${text}</p>${when(action, action)}</div>`;
/** ui/alert.tsx. v: info, warn, danger, ok. */
export const note = (text, { v = 'info', title, icon: name = { info: 'info', warn: 'triangle-alert', danger: 'octagon-alert', ok: 'circle-check' }[v], action = '' } = {}) => `<div class="note note-${v}" role="note">${icon(name)}<div>${when(title, `<p class="note-t">${title}</p>`)}<p>${text}</p></div>${action}</div>`;
/** Key and value pairs. */
export const facts = (pairs) => `<dl class="facts">${pairs.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('')}</dl>`;
/** section-tabs.tsx: a column beside the content on a desktop, a scrolling row on touch. tabs: [label, page key]. */
export const sideTabs = (tabs, active, body, name = 'Sections') => `<div class="split"><nav class="side-tabs" aria-label="${name}">${tabs.map(([label, key]) => `<a href="${key}.html"${label === active ? ' aria-current="page"' : ''}>${label}</a>`).join('')}</nav><div class="split-b">${each(body)}</div></div>`;

/* ---------- Media ---------- */
export const poster = (m, cls = '') => `<img class="poster ${cls}" src="${m.img}" alt="Poster of ${esc(m.name)}" width="400" height="600">`;
/** add-media-card.tsx and the library cards. action: the button under the title. over: HTML on the poster. */
export const posterCard = (m, { action = 'View', v = 'outline', over = '', sub = m.year } = {}) => `<li class="media"><a class="media-p" href="${m.page}.html">${poster(m)}${over}</a><p class="media-y">${sub}</p><p class="media-t">${m.name}</p>${when(action, action && (action.startsWith('<') ? action : btn(action, { v, href: action === 'View' ? `${m.page}.html` : undefined, cls: 'btn-wide' })))}</li>`;
/** virtual-media-grid.tsx: 2 to 5 columns. row: one line that scrolls on touch (recommended-media-carousel.tsx). */
export const mediaGrid = (cards, { row = false } = {}) => `<ul class="${row ? 'media-row' : 'media-grid'}">${each(cards)}</ul>`;
/** media-detail-hero.tsx. actions: the row of buttons; primary: the button that stays visible on a phone. */
export const hero = ({ m, badges, title = m.name, text, tags = [], meta, cast, primary = '', actions = [] }) => `<header class="hero">${poster(m, 'hero-p')}<div class="hero-b"><p class="hero-s">${each(badges)}</p><h1>${title}</h1>${when(text, `<p class="muted hero-t">${text}</p>`)}${when(tags.length, `<p class="chips">${tags.map((g) => badge(g)).join('')}</p>`)}${when(meta, `<p class="tiny">${meta}</p>`)}${when(cast, `<p class="tiny">${cast}</p>`)}<div class="hero-a"><div class="hero-primary">${primary}${btn('More actions', { v: 'outline', icon: 'ellipsis' })}</div><div class="hero-all">${each(actions)}</div></div></div></header>`;

/* ---------- Lists (data-list/) ---------- */
/** data-list-toolbar.tsx. filters: buttons that become one Filters button on touch. */
export const toolbar = (placeholder, { filters = [], actions = [], primary = '', count = filters.length } = {}) => `<div class="toolbar"><label class="search">${icon('search')}<input class="input" type="search" placeholder="${esc(placeholder)}" aria-label="${esc(placeholder)}"></label><div class="toolbar-f">${each(filters)}</div>${when(count, `<button type="button" class="btn btn-outline toolbar-one">${icon('sliders-horizontal')}Filters <b class="count">${count}</b></button><span class="grow"></span>`)}${when(count, btn('Select', { v: 'outline', icon: 'list-checks', only: true, cls: 'toolbar-one' }))}${each(actions)}${primary}</div>`;
/** data-list-bulk-bar.tsx. On touch it shows only after a selection, so the design hides it there. */
export const bulk = (label, actions = [], { picked = false } = {}) => `<div class="bulk${picked ? ' is-on' : ''}"><label>${check(label, picked)}<span>${label}</span></label><div class="bulk-a">${each(actions)}</div>${btn('Deselect All', { v: 'ghost', size: 'sm' })}</div>`;
/**
 * data-list.tsx. One markup for the desktop table and the touch cards.
 * cols: [{ label, w: a grid track, m: title | subtitle | status | meta | wide | hidden }]: m is the place in the card.
 * groups: [{ label, count, rows }]; rows: [{ cells: [html], actions: [html], href, sub: true (indented), open: html under the row }]
 * scroll: keep the table on touch and scroll it sideways (logs). select: false removes the check boxes.
 */
export const list = ({ cols, rows, groups = [{ rows }], select: pick = true, scroll = false, label = 'Results', actionsW = '96px', nohead = false }) => {
  const hasActions = groups.some((g) => g.rows.some((r) => r.actions?.length));
  const tracks = [pick && '28px', ...cols.map((c) => c.w ?? 'minmax(0,1fr)'), hasActions && actionsW].filter(Boolean).join(' ');
  const head = when(!nohead, `<div class="tr th" role="row">${when(pick, `<span role="columnheader">${check('Select all')}</span>`)}${cols.map((c) => `<span role="columnheader"${c.end ? ' class="end"' : ''}>${c.label}</span>`).join('')}${when(hasActions, '<span role="columnheader"><span class="sr-only">Actions</span></span>')}</div>`);
  const row = (r) => `<div class="tr${r.sub ? ' is-sub' : ''}${r.picked ? ' is-picked' : ''}${r.cls ? ` ${r.cls}` : ''}" role="row">${when(pick, `<span class="td-check" role="cell">${check('Select row', r.picked)}</span>`)}${cols.map((c, i) => `<div class="td${c.end ? ' end' : ''}" role="cell" data-m="${c.m ?? 'meta'}">${r.cells[i] ?? ''}</div>`).join('')}${when(hasActions, `<div class="td-a" role="cell">${each(r.actions)}</div>`)}</div>${when(r.open, `<div class="tr-open">${r.open}</div>`)}`;
  return `<div class="list${scroll ? ' is-scroll' : ''}" role="table" aria-label="${esc(label)}" style="--cols:${tracks}">${head}${groups.map((g) => `${when(g.label, `<div class="tr-group" role="row"><span role="cell">${icon('chevron-down')}${g.label} <b>${g.count ?? g.rows.length}</b></span></div>`)}${g.rows.map(row).join('')}`).join('')}</div>`;
};
/** Two lines in one cell. */
export const two = (a, b) => `<span class="two"><b>${a}</b><small>${b}</small></span>`;
/** data-list-pagination.tsx */
export const pager = (to, total = to, size = 50) => `<nav class="pager" aria-label="Pages"><span>Showing <b>1–${to}</b> of <b>${total}</b></span><span class="pager-n">${btn('Previous page', { v: 'ghost', icon: 'chevron-left', only: true, off: true, size: 'sm' })}<b aria-current="page">1</b>${btn('Next page', { v: 'ghost', icon: 'chevron-right', only: true, off: total <= size, size: 'sm' })}</span><span class="end">Items: <b>${size}</b></span></nav>`;

/* ---------- Layers ---------- */
const closeBtn = btn('Close', { v: 'ghost', icon: 'x', only: true, size: 'sm', cls: 'x-close' });
/** responsive-dialog.tsx: a dialog on a desktop, a bottom sheet on touch. w: its width in pixels. */
export const dialog = ({ title, desc, body, foot, w = 384, cls = '' }) => `<div class="layer"><div class="scrim"></div><div class="dialog ${cls}" role="dialog" aria-modal="true" aria-label="${esc(title)}" style="--w:${w}px"><i class="grab"></i><header class="dialog-h"><h2>${title}</h2>${when(desc, `<p class="muted">${desc}</p>`)}</header><div class="dialog-b">${each(body)}</div>${when(foot, `<footer class="dialog-f">${each(foot)}</footer>`)}${closeBtn}</div></div>`;
/** ui/sheet.tsx: a panel on the right. */
export const sheet = ({ title, desc, body, foot }) => `<div class="layer"><div class="scrim"></div><div class="sheet" role="dialog" aria-modal="true" aria-label="${esc(title)}"><header class="dialog-h"><h2>${title}</h2>${when(desc, `<p class="muted">${desc}</p>`)}</header><div class="dialog-b">${each(body)}</div>${when(foot, `<footer class="dialog-f">${each(foot)}</footer>`)}${closeBtn}</div></div>`;
/** ui/dropdown-menu.tsx. items: [icon, label, { danger, on, note }] or '-' for a line. at: CSS position. */
export const menu = (items, { at = '', head = '' } = {}) => `<div class="menu" role="menu" style="${at}">${when(head, `<div class="menu-h">${head}</div>`)}${items.map((i) => (i === '-' ? '<hr>' : `<button type="button" role="menuitem" class="${i[2]?.danger ? 'is-danger' : ''}">${i[0] ? icon(i[0]) : ''}<span>${i[1]}</span>${i[2]?.note ? `<small>${i[2].note}</small>` : ''}${i[2]?.on ? icon('check') : ''}</button>`)).join('')}</div>`;
/** ui/sonner.tsx */
export const toast = (text, name = 'circle-check') => `<div class="toast" role="status">${icon(name)}<span>${text}</span></div>`;

/* ---------- The frame of the app ---------- */
const NAV = [
  ['Application', [['dashboard', 'Dashboard', 'house'], ['shows', 'Shows', 'tv', 'add-show'], ['movies', 'Movies', 'clapperboard', 'add-movie'], ['watchlists', 'Watchlists', 'list-checks'], ['requests', 'Requests', 'inbox'], ['torrents', 'Torrents', 'download', '', 'admin'], ['imports', 'Imports', 'folder-input', '', 'admin'], ['encodes', 'Encodes', 'film', '', 'admin']]],
  ['System', [['users', 'Users', 'users'], ['indexers', 'Indexers', 'search'], ['set-general', 'Settings', 'settings'], ['storage', 'Status', 'activity'], ['logs', 'Logs', 'scroll-text']], 'admin'],
];
const TABS = [['dashboard', 'Home', 'house'], ['shows', 'Shows', 'tv'], ['movies', 'Movies', 'clapperboard'], ['watchlists', 'Watchlists', 'list-checks']];
/** The user menu at the end of the menu. */
export const userCard = (admin = true) => `<span class="avatar">${icon('user-round')}</span><span class="two"><b>${admin ? 'demo' : 'alex'}@film.test</b><small>${admin ? 'Administrator' : 'User'}</small></span>`;
/**
 * app-sidebar.tsx, dashboard-header.tsx and mobile-tab-bar.tsx around a page.
 * nav: the key of the active menu item. crumbs: [[label, page key], ...], the last one is the page. over: a dialog, sheet or menu. admin: false shows the menu of a normal user.
 * extra: planned menu items, [key, label, icon] after Movies.
 */
export const shell = ({ nav, crumbs, body, over = '', admin = true, extra = [], sideOpen = false }) => {
  const here = (key) => (key === nav ? ' aria-current="page"' : '');
  const item = ([key, label, name, add]) => `<li><a href="${key}.html"${here(key)}>${icon(name)}<span>${label}</span></a>${when(add && admin, `<a class="side-add" href="${add}.html" aria-label="Add ${label.toLowerCase()}">${icon('plus')}</a>`)}</li>`;
  const group = ([title, items, only]) => when(!only || admin, `<p class="side-l">${title}</p><ul>${items.filter((i) => !i[4] || admin).flatMap((i) => (i[0] === 'movies' ? [i, ...extra] : [i])).map(item).join('')}</ul>`);
  const active = TABS.some(([k]) => k === nav);
  return `<a class="skip" href="#main">Skip to content</a>
<div class="shell${sideOpen ? ' is-side-open' : ''}">
<aside class="side"><header class="side-h"><a class="brand" href="dashboard.html">${mark()}<span class="two"><b>MiraMedia</b><small>${VERSION}</small></span></a><a class="btn btn-ghost btn-icon btn-sm" href="notifications.html" aria-label="Notifications">${icon('bell')}</a></header><nav class="side-n" aria-label="Main">${NAV.map(group).join('')}</nav><footer class="side-f"><button type="button" class="user">${userCard(admin)}${icon('chevrons-up-down')}</button></footer></aside>
<div class="inset"><header class="top"><button type="button" class="btn btn-ghost btn-icon" aria-label="Toggle sidebar">${icon('panel-left')}</button><i class="bar"></i><nav class="crumbs" aria-label="Breadcrumb"><ol>${crumbs.map(([label, key], i) => `<li>${i < crumbs.length - 1 && key ? `<a href="${key}.html">${label}</a>` : `<span${i === crumbs.length - 1 ? ' aria-current="page"' : ''}>${label}</span>`}</li>`).join(icon('chevron-right'))}</ol></nav></header>
<main id="main" class="page">${each(body)}</main></div>
<nav class="tabbar" aria-label="Primary">${TABS.map(([key, label, name]) => `<a href="${key}.html"${here(key)}>${icon(name)}<span>${label}</span></a>`).join('')}<a href="more.html"${active ? '' : ' aria-current="true"'}>${icon('menu')}<span>More</span></a></nav>
</div>${over}`;
};
