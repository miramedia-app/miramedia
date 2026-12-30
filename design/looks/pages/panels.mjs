// Dialogs, sheets and menus on top of the library pages.
import { circus, elaine, general, phantom, raider, train, world } from '../library.mjs';
import { badge, btn, card, check, dialog, empty, facts, field, icon, input, list, menu, select, sheet, switchRow, textarea, toast, userCard } from '../parts.mjs';
import { addBody, movieBody, showBody } from './library.mjs';

const behind = (title, nav, crumbs, body, extra = {}) => ({ title, nav, crumbs: [['Dashboard', 'dashboard'], ...crumbs], body, ...extra });
const onMovie = (title, over) => behind(title, 'movies', [['Movies', 'movies'], ['The Great Train Robbery']], movieBody(), { over });
const onShow = (title, over) => behind(title, 'shows', [['Shows', 'shows'], ['The Exploits of Elaine']], showBody(), { over });
const hint = (kind) => `Use global default, accept Any, or restrict to specific ${kind}.`;

const prefs = ({ title, name, noun, auto, metadata }) => sheet({ title, desc: name, body: [
  field('Preferred Quality', select('Use global default'), hint('qualities')),
  field('Preferred Codec', select('Use global default'), hint('codecs')),
  field('Subtitle Languages', input({ placeholder: 'Add a language' }), 'Leave empty to use global default.'),
  field('Continuous Download', select('Use global default'), auto),
  field('Quality Upgrades', select('Use global default'), `Download a better ${noun === 'movie' ? 'file' : 'file of an episode'} after the first one. Needs continuous download.`) + field('Upgrade Until', select('Use global default')),
  '<hr>',
  switchRow(`Skip this ${noun}`, 'Prevent automatic downloads.'),
  switchRow('Keep forever', 'Library prune will never delete this title’s files.'),
  '<hr>',
  field('Library', `<div class="fill">${select('Silent cinema', { label: 'Library' })}${btn('Move files', { v: 'outline', icon: 'folder-input' })}</div>`),
  '<hr>',
  field(metadata[0], btn('Refresh Metadata', { v: 'outline', icon: 'refresh-cw', cls: 'btn-wide' }), metadata[1]),
] });

const chips = (labels) => `<div class="chips">${labels.map((l) => btn(l, { v: 'outline', size: 'sm' })).join('')}</div>`;
const RESULTS = [['1080p H.264', '1080p', '0.50GB', 21, 310], ['720p H.265', '720p', '0.27GB', 13, 220], ['720p H.264', '720p', '0.26GB', 8, 210], ['480p VP9', '480p', '0.08GB', 4, 100]];
const search = () => dialog({ title: 'Download a Movie', desc: 'Search and download torrents for this movie.', w: 880, body: [
  btn('Diagnose', { v: 'link', href: 'diagnose.html', cls: 'tiny' }),
  `<details><summary>Preview recovery</summary><p>The original video is present. Retry the import without downloading it again.</p><details><summary>Review</summary><p>Confirm this action before 6:05 PM. A change to the selection requires a new review.</p>${btn('Cancel', {v:'outline'})}${btn('Confirm')}</details></details>`,
  card({ cls: 'box', body: [
    `<p class="cap">Searching for</p><p class="two"><b>The Great Train Robbery</b></p>`,
    `<div class="fields" style="--n:2">${field('Quality', chips(['4K (UHD)', '1080p (Full HD)', '720p (HD)', 'SD']))}${field('Codec', chips(['H.265 (HEVC)', 'H.264 (AVC)', 'AV1']))}</div>`,
    '<details><summary>Local filters</summary>Words and phrases, Match in, Source, Maximum age (days), Minimum bytes, Maximum bytes, Seeder count</details>',
    `<label class="pick">${check('Custom search query')}Custom search query</label>`,
    field('Variant <span class="muted">(optional)</span>', input({ placeholder: 'e.g. remux, director-cut', label: 'Variant (optional)' }), 'Needed only to keep a second copy at the same quality as a file you already have.'),
    `<p class="line">${btn('Search', { v: 'outline', icon: 'search' })}<span class="tiny">4 results</span></p>`,
  ] }),
  list({ label: 'Results', select: false, cols: [{ label: 'Title', w: 'minmax(0,2.4fr)', m: 'title' }, { label: 'Quality', w: '80px', m: 'status' }, { label: 'Size', w: '80px' }, { label: 'Seed', w: '60px' }, { label: 'Score', w: '60px' }, { label: 'Indexer', w: '90px' }, { label: 'Action', w: '100px', end: true, m: 'wide' }],
    rows: RESULTS.map(([t, q, size, seed, score], i) => ({ cells: [`The Great Train Robbery (1903) ${t}${i === 3 ? '<br><small>Previously seen · 2 h ago · 2 sources</small>' : ''}`, badge(q, 'line'), size, seed, score, 'Archive', btn(i === 3 ? 'Refresh' : 'Download', { v: i === 3 ? 'outline' : 'secondary', size: 'sm' })] })) }),
] });

const RULES = [['1080p (Full HD): +300', 'H.264: +10'], ['720p (HD): +200', 'H.265: +20'], ['720p (HD): +200', 'H.264: +10']];
const diag = () => dialog({ title: 'Diagnose', desc: 'This report runs a new search, so it can differ from the results in the Search dialog. It does not download.', w: 520, foot: btn('Run again', { v: 'outline' }), body: [
  '<p>4 of 4 releases explained: 3 accepted, 1 rejected.</p>',
  `<ul class="diag">${RESULTS.map(([t], i) => `<li><p class="line"><b>The Great Train Robbery (1903) ${t}</b>${badge(i < 3 ? 'Accepted' : 'Rejected', i < 3 ? 'solid' : 'danger')}</p><p class="tiny">Archive · ${i === 0 ? 'Media ID · Final check · 10/1/2026, 5:00 PM · movie' : 'Title check'}</p>${(i < 3 ? [`Rank ${i + 1}, score ${[310, 220, 210][i]}`, `Quality ${RULES[i][0]}`, `Codec ${RULES[i][1]}`] : ['Too few seeders. Score 0.', '1 seeders, limit 2']).map((x) => `<p class="tiny">${x}</p>`).join('')}</li>`).join('')}</ul>`,
  '<p class="tiny">Created 10/1/2026, 6:00:00 PM. The report starts after the removal of duplicates and of releases for other seasons or episodes.</p>',
] });

const EPS = [['S01E01', 'The Clutching Hand', 1], ['S01E02', 'The Twilight Sleep', 1], ['S01E03', 'The Vanishing Jewels', 1], ['S01E04', 'The Frozen Safe', 0], ['S01E05', 'The Poisoned Room', 0], ['S01E06', 'The Vampire', 0]];
const subtitles = () => dialog({ title: 'Subtitles — The Exploits of Elaine', desc: 'Manage subtitles for all downloaded episodes.', w: 520, foot: btn('Download missing'), body: [`<div class="ep-rows">${EPS.map(([e, t, ok]) => `<div class="ep-row"><span class="mono">${e}</span><span>${t}</span>${ok ? `<span class="tone-ok">${icon('captions')}</span>${badge('English')}` : icon('captions-off')}</div>`).join('')}</div>`] });

const deleteIt = () => dialog({ title: 'Delete episode files?', desc: 'This will delete all files for this episode from disk and mark it as skipped. This cannot be undone.', w: 448, foot: [btn('Cancel', { v: 'outline' }), btn('Delete', { v: 'danger' })], body: [
  `<label class="pick">${check('Add source torrent to deny list')}Add source torrent to deny list</label>`,
  field('Type <strong>delete</strong> to confirm', input({ label: 'Type delete to confirm' })),
] });

const SESSIONS = [['Firefox on macOS', '10/1/2026, 5:58:00 PM', '10/1/2026, 2:58:00 PM'], ['Safari on iPhone', '10/1/2026, 3:12:00 PM', '9/29/2026, 8:10:00 PM'], ['Chrome on Windows', '9/28/2026, 9:02:00 PM', '9/21/2026, 7:45:00 PM']];
const account = () => {
  const box = (title, desc, body) => card({ cls: 'box', body: [`<div><h3 class="card-t">${title}</h3><p class="muted">${desc}</p></div>`, body] });
  return [card({ title: 'Account', desc: 'Update your account email and password', action: btn('Save', { v: 'secondary', icon: 'check', off: true }), body: [
    box('Email', 'Update your account email address', `<div class="fields" style="--n:2">${field('Current Email', input({ value: 'demo@film.test', off: true, label: 'Current Email' }))}${field('New Email', input({ placeholder: 'Leave empty to keep current email' }))}</div>`),
    box('Password', 'Update your account password', `<div class="fields" style="--n:2">${field('New Password', input({ placeholder: 'Enter new password', type: 'password' }))}${field('Confirm Password', input({ placeholder: 'Confirm new password', type: 'password' }))}</div>`),
    box('Confirm the change', 'A new email or password needs your current password.', `<div class="fields" style="--n:2">${field('Current Password', input({ placeholder: 'Enter current password', type: 'password' }))}</div>`),
    box('Viewing activity', 'Clear watched status and playback progress. Your custom watchlists are not removed.', `<p>${btn('Delete', { v: 'danger', icon: 'trash-2', size: 'sm' })}</p>`),
  ] }),
  card({ title: 'Two-factor authentication', desc: 'The login with your password also asks for a code from an authenticator app.', action: badge('Off'), body: [`<p>${btn('Set up', { size: 'sm' })}</p>`] }),
  card({ title: 'Active sessions', desc: 'Browsers and apps that use your account.', action: btn('Log out others', { v: 'outline', size: 'sm' }), body: SESSIONS.map(([device, used, since], i) => `<div class="line between"><div><p class="line"><b>${device}</b>${i ? '' : badge('This session')}</p><p class="muted">Last active ${used} · Logged in ${since}</p></div>${i ? btn('Log out', { v: 'outline', size: 'sm' }) : ''}</div>`) }),
  card({ title: 'Notifications', desc: 'Select the messages that go to your inbox.', body: [
    switchRow('Requests', 'Your request was approved or rejected, or the title is ready to watch.', true),
    switchRow('Library', 'Downloads, imports, and titles that could not be added.', true),
    switchRow('System', 'Updates and problems with a service that MiraMedia uses.', true),
  ] }),
  card({ title: 'Trakt', desc: 'Import what you watched from your Trakt account. MiraMedia does not change Trakt.', body: [`<div class="line between"><p>No account is connected.</p>${btn('Connect', { size: 'sm' })}</div>`] }),
  card({ title: 'API Tokens', desc: 'Personal access tokens for headless API use. Send as <code>Authorization: Bearer mm_…</code>. Choose scopes at creation — existing tokens without scopes no longer work after upgrade.', action: btn('Add Token', { v: 'outline', icon: 'plus', size: 'sm' }), body: [empty('No API tokens yet.')] })];
};
const userMenu = () => menu([['user-cog', 'My Account'], '-', ['book-open', 'Documentation'], ['life-buoy', 'Support'], '-', ['sun', 'Light Mode'], '-', ['log-out', 'Log Out']], { head: userCard() }).replace('class="menu"', 'class="menu user-menu"');

const asUser = (title, over) => behind(title, 'movies', [['Movies', 'movies'], ['Add']], addBody('movie', [general, phantom, circus, train, world], false), { admin: false, over });

export default {
  'request-movie': () => asUser('Request a movie', dialog({ title: 'Request Movie', desc: 'Submit a request for <strong>The Phantom of the Opera (1925)</strong>.', foot: btn('Submit Request'), body: [
    field('Preferred Quality', select('default', { label: 'Preferred Quality' })),
    field('Note (optional)', textarea({ value: 'For our silent film night.', placeholder: 'Any additional details...', label: 'Note (optional)' })),
  ] })),
  'movie-settings': () => onMovie('Movie settings', prefs({ title: 'Movie Settings', name: 'The Great Train Robbery', noun: 'movie', auto: 'Auto-download this movie when available.', metadata: ['Refresh Metadata', 'Re-fetch title, overview, rating, and poster from the metadata provider.'] })),
  'show-settings': () => onShow('Show settings', prefs({ title: 'Show Settings', name: 'The Exploits of Elaine', noun: 'show', auto: 'Auto-download new episodes as they air.', metadata: ['Metadata', ''] })),
  player: () => onMovie('Player', dialog({ title: 'The Great Train Robbery (1903)', w: 800, foot: btn('Download', { v: 'outline', size: 'sm', icon: 'download' }), body: [
    `<div class="stage"><img class="stage-bg" src="/media/train.jpg" alt=""><img src="/media/train.jpg" alt="Still from The Great Train Robbery"><div class="ctrl"><div class="progress" role="progressbar" aria-label="Playback" aria-valuenow="0" aria-valuemin="0" aria-valuemax="5"><i style="width:0"></i></div>${btn('Play', { v: 'ghost', icon: 'play', only: true, size: 'sm' })}<span class="num">0:00 / 0:05</span><span class="grow"></span>${btn('Mute', { v: 'ghost', icon: 'volume-2', only: true, size: 'sm' })}${btn('Full screen', { v: 'ghost', icon: 'maximize', only: true, size: 'sm' })}${btn('More actions', { v: 'ghost', icon: 'ellipsis-vertical', only: true, size: 'sm' })}</div></div>`,
  ] })),
  search: () => onMovie('Search releases', search() + toast('Found 3 live results.', 'info')),
  diagnose: () => onMovie('Diagnose a search', search() + diag()),
  'subtitle-search': () => onShow('Search subtitles', subtitles()),
  'add-to-watchlist': () => onMovie('Add to a watchlist', dialog({ title: 'Add to Watchlist', desc: 'Choose an existing list or create one inline.', foot: btn('Add'), body: [field('Watchlist', select('Silent film night', { label: 'Watchlist' })), btn('New list', { v: 'link' })] })),
  'delete-media': () => onShow('Delete a title', deleteIt()),
  'account-menu': () => behind('Account menu', 'account', [['Account', 'account'], ['Settings']], account(), { over: userMenu() }),
};
