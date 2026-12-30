// Dashboard, shows, movies, and the pages of one show or movie.
import { EPISODES, MOVIES, SHOWS, circus, elaine, general, houdini, raider, train, world } from '../library.mjs';
import { badge, btn, bulk, empty, hero, icon, list, mediaGrid, more, pager, poster, posterCard, progress, section, stat, stats, toolbar } from '../parts.mjs';

const card = (m, admin) => (m.missing ? posterCard(m, admin ? { action: 'Add', v: 'primary' } : { action: 'Request', v: 'secondary' }) : posterCard(m));
const trending = (title, items, admin = true) => section(title, mediaGrid(items.map((m) => card(m, admin)), { row: true }), btn(title === 'Trending Shows' ? 'More shows' : 'More movies', { v: 'ghost', end: 'chevron-right', href: 'discover.html' }));

const CONTINUE = [[train, '1903', 30], [circus, '1928', 55], [elaine, 'S01E03', 45], [houdini, 'S01E03', 71], [raider, 'S01E03', 19]];
const resume = ([m, sub, pct]) => `<li class="media"><a class="media-p" href="player.html">${poster(m)}<span class="media-play">${icon('play')}</span>${progress(pct)}</a><div class="cw-t"><div><p class="media-t">${m.name}</p><p class="tiny">${sub}</p></div>${more()}</div></li>`;

export const dashBody = ({ admin = true, counts = ['003', '004', '002', '003'], resumed = false } = {}) => `<div class="stack page-wide-gap">${stats([stat('Shows', counts[0], 'Total tracked shows', 'shows.html'), stat('Movies', counts[1], 'Total tracked movies', 'movies.html'), stat('Requests', counts[2], 'Pending media requests', 'requests.html'), stat('Torrents', counts[3], 'Active torrents/NZBs', 'torrents.html')])}${resumed ? section('Continue Watching', mediaGrid(CONTINUE.map(resume), { row: true })) : ''}${trending('Trending Shows', SHOWS, admin)}${trending('Trending Movies', MOVIES, admin)}</div>`;

const bar = (what, add, href) => toolbar(`Search or filter ${what}…`, { filters: [btn('Name A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Views', { v: 'outline', icon: 'bookmark' })], primary: btn(add, { icon: 'plus', href }) });
const over = (html) => `<span class="media-over">${html}</span>`;
const DONE = `${icon('circle-check')}<span class="sr-only">Fully downloaded</span>`;

export const showsBody = () => [bar('shows', 'Add Show', 'add-show.html'), mediaGrid([[elaine, '6/8'], [raider], [houdini]].map(([m, n]) => posterCard(m, { over: over(n ? badge(n) : DONE) }))), pager(3)];
export const moviesBody = (menu = '') => [`<div class="rel">${bar('movies', 'Add Movie', 'add-movie.html')}${menu}</div>`, mediaGrid([circus, general, train, world].map((m) => posterCard(m, { over: [circus, train].includes(m) ? over(DONE) : '' }))), pager(4)];
const tabs = (active) => `<div class="pl-tabs" role="tablist" aria-label="Media type">${['Shows', 'Movies'].map((t) => `<button type="button" role="tab" aria-selected="${t === active}">${t}</button>`).join('')}</div>`;
export const addBody = (kind, items, admin = true) => [`<form class="search-form" role="search"><input class="input" type="search" placeholder="Search for a ${kind}…" aria-label="Search for a ${kind}…">${btn('Search', { icon: 'search' })}</form>`, mediaGrid(items.map((m) => card(m, admin)), { row: true })];

const detail = (m, meta, settings, play = false) => `<div class="lead">${hero({ m, badges: [badge('Wanted')], text: m.overview, tags: m.genres, meta, cast: m.cast, primary: btn(play ? 'Play' : 'Search', { icon: play ? 'play' : 'search', href: play ? 'player.html' : 'search.html' }), actions: [btn('Search', { v: 'outline', icon: 'search', size: 'sm', href: 'search.html' }), btn('Subtitles', { v: 'outline', icon: 'captions', size: 'sm', href: 'subtitle-search.html' }), btn('Watchlists', { v: 'outline', icon: 'list-checks', size: 'sm', href: 'add-to-watchlist.html' }), btn('Watched', { v: 'outline', icon: 'eye', size: 'sm' }), btn('Settings', { v: 'outline', icon: 'settings', size: 'sm', href: settings }), btn('Delete', { v: 'danger', icon: 'trash-2', size: 'sm', href: 'delete-media.html' })] })}</div>`;
const states = (label) => bulk(label, [btn('Watched', { v: 'secondary', icon: 'eye', size: 'sm' }), btn('Unwatched', { v: 'secondary', icon: 'eye-off', size: 'sm' }), btn('Wanted', { v: 'secondary', icon: 'check', size: 'sm' }), btn('Skipped', { v: 'secondary', icon: 'ban', size: 'sm' }), btn('Delete', { v: 'danger', icon: 'trash-2', size: 'sm' })]);
const acts = (...names) => names.map(([label, name]) => btn(label, { v: 'ghost', icon: name, only: true, size: 'sm' }));
const heading = (title, body) => `<section class="section"><header class="section-h"><h2 class="is-small">${title}</h2></header>${body}</section>`;
const line = (...parts) => `<span class="line">${parts.join('')}</span>`;
const status = (s) => badge(s, s === 'Wanted' ? 'soft' : 'solid');

const episodes = [
  { cells: [line(icon('chevron-down'), 'Season 1'), '', `${badge('S01', 'line')} ${badge('6/14', 'line')}`, '', '', status('Wanted')], actions: [...acts(['Search', 'search'], ['Subtitles', 'captions-off']), more()] },
  ...EPISODES.map((t, i) => ({ sub: true, cells: [line(icon('chevron-right'), t), '', badge(`S01E${String(i + 1).padStart(2, '0')}`, 'line'), '', '', status(i < 6 ? 'Downloaded' : 'Wanted')], actions: [...acts(['Search', 'search'], ['Subtitles', 'captions-off']), more()] })),
];
const COLS = [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Type', w: '90px' }, { label: 'S/E', w: '120px' }, { label: 'Language', w: '100px' }, { label: 'Quality', w: '90px' }, { label: 'Status', w: '110px', m: 'status' }];
const TORRENT_COLS = [{ label: 'Torrent', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'S / E', w: '120px' }, { label: 'Quality', w: '90px' }, { label: 'Progress', w: 'minmax(160px,1.3fr)', m: 'wide' }, { label: 'Status', w: '110px', m: 'status' }];

export const showBody = () => [
  detail(elaine, '1914 · 1 Season · 14 Episodes', 'show-settings.html'),
  heading('Downloads', `<div class="stack">${states('Select all seasons')}${list({ label: 'Episodes', cols: COLS, rows: episodes, actionsW: '112px' })}</div>`),
  heading('Torrents', `<div class="stack">${bulk('Select all torrents', [btn('Pause', { v: 'secondary', icon: 'pause', size: 'sm' }), btn('Start', { v: 'secondary', icon: 'play', size: 'sm' }), btn('Delete', { v: 'danger', icon: 'trash-2', size: 'sm' })])}${list({ label: 'Torrents', cols: TORRENT_COLS, actionsW: '112px', rows: [{ cells: ['The Exploits of Elaine 1914 S01E07 720p', badge('S01E07', 'line'), badge('720p', 'line'), `<div class="meter">${progress(14)}<p><span>681.0 KB/s</span><span>6S / 1P</span><span>14%</span></p></div>`, badge('Downloading')], actions: [...acts(['Pause', 'pause'], ['Retry', 'rotate-ccw']), more()] }] })}</div>`),
];

export const movieBody = () => [
  detail(train, '1903 · 0h 13m', 'movie-settings.html', true),
  heading('Downloads', `<div class="stack">${states('Select all files')}${list({ label: 'Files', cols: COLS.filter((c) => c.label !== 'S/E'), rows: [{ cells: ['The Great Train Robbery (1903).webm', badge('Video', 'line'), 'English', badge('480p', 'line'), badge('Imported', 'solid')], actions: [...acts(['Play', 'play']), more()] }] })}</div>`),
  heading('Torrents', empty('No torrents for this movie.')),
];

const page = (title, nav, crumbs, body) => ({ title, nav, crumbs: [['Dashboard', 'dashboard'], ...crumbs], body });
const FILTERS = `<div class="menu filter-menu" role="listbox" aria-label="Filter by"><p class="tiny">Filter by</p>${['Status', 'Genre', 'Decade'].map((o) => `<button type="button" role="option">${o}</button>`).join('')}</div>`;

export default {
  dashboard: () => ({ title: 'Dashboard', nav: 'dashboard', crumbs: [['Dashboard']], body: dashBody() }),
  'dashboard-member': () => ({ title: 'Dashboard', nav: 'dashboard', crumbs: [['Dashboard']], admin: false, body: dashBody({ admin: false, counts: ['002', '003', '001', '002'], resumed: true }) }),
  discover: () => page('Discover', 'discover', [['Discover']], [tabs('Shows'), ...addBody('show', SHOWS)]),
  shows: () => page('Shows', 'shows', [['Shows']], showsBody()),
  show: () => page('The Exploits of Elaine', 'shows', [['Shows', 'shows'], ['The Exploits of Elaine']], showBody()),
  'add-show': () => page('Add a show', 'shows', [['Shows', 'shows'], ['Add']], addBody('show', SHOWS)),
  movies: () => page('Movies', 'movies', [['Movies']], moviesBody()),
  'library-filters': () => page('Movies', 'movies', [['Movies']], moviesBody(FILTERS)),
  movie: () => page('The Great Train Robbery', 'movies', [['Movies', 'movies'], ['The Great Train Robbery']], movieBody()),
  'add-movie': () => page('Add a movie', 'movies', [['Movies', 'movies'], ['Add']], addBody('movie', MOVIES)),
};
