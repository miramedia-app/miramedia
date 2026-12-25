// Planned pages: the future direction of specs/ (FUT-… items). They use the parts and the page shapes of the present app.
import { circus, elaine, general, houdini, raider, train, SHOWS } from '../library.mjs';
import { badge, btn, card, check, code, dialog, facts, field, fields, icon, input, list, menu, more, note, pager, poster, posterCard, mediaGrid, section, select, sideTabs, stat, stats, switchRow, toggle, toolbar, two } from '../parts.mjs';
import { moviesBody, movieBody } from './library.mjs';
import activity from './activity.mjs';
import watching from './watching.mjs';
import system from './system.mjs';
import { signinFrame } from './signin.mjs';

const crumbs = (...rest) => [['Dashboard', 'dashboard'], ...rest];
const app = (title, nav, trail, body, rest = {}) => ({ title, nav, crumbs: crumbs(...trail), body, ...rest });
const cancel = btn('Cancel', { v: 'outline' });
const small = (label, name, off = false) => btn(label, { v: 'ghost', icon: name, only: true, size: 'sm', off });
const row = (...parts) => `<div class="pl-row">${parts.join('')}</div>`;
const lab = (text) => `<span class="pl-lab">${text}</span>`;
const mono = (text) => `<span class="mono">${text}</span>`;

/* ---------- Frames ---------- */
const SET_TABS = [['General', 'set-general'], ['Updates', 'set-updates'], ['Metadata', 'set-metadata'], ['Torrents', 'set-torrents'], ['Indexers', 'set-indexers'], ['Scores', 'set-scores'], ['Subtitles', 'set-subtitles'], ['Imports', 'set-imports'], ['Libraries', 'set-libraries'], ['Playback', 'set-playback'], ['Encodes', 'set-encodes'], ['Watchlists', 'set-watchlists'], ['Requests', 'set-requests'], ['Notifications', 'set-notifications'], ['Authentication', 'set-authentication']];
const settingsBar = toolbar('Search settings…', { count: 0, actions: [btn('Export', { v: 'outline', icon: 'download' }), btn('Import', { v: 'outline', icon: 'upload' }), btn('Reset All', { v: 'outline', icon: 'rotate-ccw' })], primary: btn('Save', { v: 'secondary', icon: 'check', off: true }) });
const settingsFoot = `<p class="tiny">Saved values override ${code('config.toml')}. Fields with an ${badge('overridden', 'line')} badge differ from the file default — hover for the original or click the reset icon to revert. Changes apply immediately, no restart required.</p>`;
const settings = (tab, title, cards) => app(title, 'set-general', [['System', 'users'], ['Settings']], [settingsBar, sideTabs(SET_TABS, tab, [...cards, settingsFoot], 'Settings')]);
const T = (label, value = '', hint = '', ph = '') => field(label, input({ value, label, placeholder: ph }), hint);
const S = (label, value, hint = '') => field(label, select(value, { label }), hint);

const STATUS_TABS = [['Storage', 'storage'], ['Database', 'database'], ['Scheduled Tasks', 'tasks'], ['Notifications', 'notification-delivery'], ['Encodes', 'encode-status'], ['Blocked Releases', 'blocked-releases'], ['Ignored Imports', 'ignored-imports'], ['Release Feeds', 'release-feeds'], ['Viewing Sync', 'sync-review'], ['Recovery', 'recovery']];
const status = (tab, body, over = '') => app('Status', 'storage', [['System', 'users'], ['Status']], sideTabs(STATUS_TABS, tab, body, 'Status'), { over });
const sec = (title, body) => section(title, body).replace('<h2>', '<h2 class="is-small">');
const tiny = (text) => `<p class="tiny">${text}</p>`;

/* ---------- Discover and collections ---------- */
const tabs = (active) => `<div class="pl-tabs" role="tablist" aria-label="Media type">${['Shows', 'Movies'].map((t) => `<button type="button" role="tab" aria-selected="${t === active}">${t}</button>`).join('')}</div>`;
const COLLECTIONS = [
  ['Unwatched westerns', 'Movies', [train], ['Genre is Western', 'Decade is 1900s or 1920s', 'Watch state is unwatched']],
  ['Silent comedies', 'Movies', [general, circus], ['Genre is Comedy', 'Decade is 1920s']],
  ['Serials to finish', 'Shows', [elaine, houdini, raider], ['List progress is partial', 'Airing is ended']],
];
const collection = ([name, kind, items, rules]) => `<li>${card({
  title: name, desc: `${kind} · ${items.length} ${items.length === 1 ? 'title' : 'titles'}`, action: more('Collection actions'),
  body: [`<div class="stack"><div class="pl-strip">${items.map((m) => poster(m)).join('')}</div><p class="chips">${rules.map((r) => badge(r)).join('')}</p></div>`, btn('Open', { v: 'outline', cls: 'btn-wide', href: 'movies.html' })],
})}</li>`;

const RULES = [['Genre', 'is any of', 'Western'], ['Decade', 'is any of', '1900s, 1920s'], ['Watch state', 'is', 'unwatched']];
const ruleRow = ([f, op, v]) => `<div class="pl-rule">${select(f, { label: 'Field' })}${select(op, { label: 'Operator' })}${select(v, { label: 'Value' })}${small('Remove rule', 'x')}</div>`;
const saveCollection = () => dialog({
  title: 'Save as Collection', desc: 'Save this filter as a private collection of movies. A title must match every rule.', w: 560,
  body: [
    field('Name', input({ value: 'Unwatched westerns', label: 'Name' }), '3 of 50 collections saved.'),
    S('Sort', 'Name A–Z'),
    field('Rules', `<div class="pl-rules">${RULES.map(ruleRow).join('')}</div>${btn('Add rule', { v: 'outline', icon: 'plus', size: 'sm', cls: 'pl-add' })}`, 'Use 1 to 32 rules.', { aside: '<span class="tiny">3 of 32</span>' }),
  ],
  foot: [cancel, btn('Save collection')],
});

/* ---------- Saved views and calendar ---------- */
const savedViews = () => menu([
  ['bookmark', 'Default', { note: 'Title A–Z' }], ['bookmark', 'Active downloads', { on: true, note: 'Downloading' }], ['bookmark', 'Finished', { note: 'Finished' }],
  '-', ['plus', 'Save current view…'], ['pencil', 'Rename “Active downloads”'], ['trash-2', 'Delete “Active downloads”', { danger: true }],
], { head: 'Saved views' }).replace('class="menu"', 'class="menu pl-views"');

const upcoming = () => watching.upcoming().body.slice(1);
const upcomingBar = toolbar('Search or filter upcoming…', { filters: [btn('Sun, Dec 27, 1914 – Tue, Jan 26, 1915', { v: 'outline', icon: 'calendar-range' }), btn('Soonest first', { v: 'outline', icon: 'arrow-up-down' })], actions: [btn('Calendar link', { v: 'outline', icon: 'calendar-plus' })] });
const FEED_URL = 'https://cinema.example.org/media/api/v1/calendar/feed/mmcal_Zk3vQ8tLw1xN7cYb4RjH2sUo9EaPdGm5.ics';
const LINKS = [['Laptop', 'mmcal_…dGm5', 'Created 10/1/2026 · Never used'], ['Phone calendar', 'mmcal_…K9d2', 'Last used 10/1/2026, 5:20:00 PM · No expiry']];
const calendarLink = () => dialog({
  title: 'Calendar link', desc: 'Show your upcoming episodes and movies in a calendar app. Anyone who has a link can read your upcoming list, so keep it private.', w: 560,
  body: [
    note('Copy it now. MiraMedia shows the full link one time.', { v: 'ok', title: 'Link created for Laptop' }),
    `<div class="pl-copy">${input({ value: FEED_URL, label: 'Calendar link' }).replace('<input', '<input readonly')}${btn('Copy', { v: 'outline', icon: 'copy' })}</div>`,
    `<div class="stack"><h3 class="switch-t">Your links</h3>${LINKS.map(([name, preview, text]) => row(two(name, `${mono(preview)} · ${text}`), small('Rotate link', 'refresh-cw'), small('Revoke link', 'trash-2'))).join('')}</div>`,
  ],
  foot: [btn('Close', { v: 'outline' }), btn('New link', { icon: 'plus' })],
});

/* ---------- Quality upgrades ---------- */
const upgrades = () => settings('Torrents', 'Settings', [
  card({ title: 'Torrent Settings', desc: 'Storage, auto-download, and post-import behavior shared across all clients.', body: [
    switchRow('Continuous download', 'Auto-fetch missing episodes/movies on a schedule.', true),
    switchRow('Quality upgrades', 'Replace a poor copy of a movie with a better one. The old file stays on disk. Needs Continuous download.', true),
    S('Upgrade until', '1080p (Full HD)', 'Stop when the best file on disk reaches this quality. A movie can set its own. Default: the highest enabled quality.'),
  ] }),
  card({ title: 'Movie Settings', desc: 'The Great Train Robbery · opened from the movie page', body: [
    S('Quality upgrades', 'Use global default', 'Use global default, turn on, or turn off for this movie.'),
    S('Upgrade until', 'Use global default', 'Best file on disk: 480p. Leave as is to use the global quality.'),
  ] }),
]);

/* ---------- Release feeds, mirror health, viewing sync ---------- */
const DECISIONS = { would_grab: ['Would grab', 'solid'], already_have: ['Already have', 'soft'], active_download: ['Active download', 'soft'], drop_score: ['Score too low', 'line'], deny_listed: ['Blocked', 'danger'], unmatched: ['Unmatched', 'line'] };
const decision = (key) => badge(...DECISIONS[key]);
const SOURCES = [['Archive', 'torznab', 'Due', '0', '10/1/2026, 5:57:00 PM', '10/1/2026, 6:12:00 PM'], ['Silent cinema', 'torznab', 'Holding', '3', '9/30/2026, 11:42:00 PM', '10/1/2026, 6:20:00 PM'], ['Serials', 'torznab', 'Due', '0', '10/1/2026, 5:57:00 PM', '10/1/2026, 6:12:00 PM'], ['Short films', 'torznab', 'Disabled', '0', '—', '—']];
const ITEMS = [
  ['The Phantom of the Opera 1925 1080p H.264', 'Archive', '0.52 GB', 'The Phantom of the Opera', 310, 'would_grab', '5:55 PM'],
  ['The Lightning Raider S01E04 720p', 'Serials', '0.21 GB', 'The Lightning Raider', 220, 'already_have', '5:52 PM'],
  ['The Lost World 1925 1080p H.264', 'Silent cinema', '0.61 GB', 'The Lost World', 280, 'active_download', '5:41 PM'],
  ['The Circus 1928 480p', 'Archive', '0.07 GB', 'The Circus', 40, 'drop_score', '5:38 PM'],
  ['The Great Train Robbery 1903 1080p x264-CMD', 'Archive', '0.48 GB', 'The Great Train Robbery', '—', 'deny_listed', '5:30 PM'],
  ['The Perils of Pauline S01E02 720p', 'Serials', '0.19 GB', '—', '—', 'unmatched', '5:12 PM'],
];
const releaseFeeds = () => status('Release Feeds', [
  note('Release feeds only observe. MiraMedia never starts a download from a feed item.'),
  sec('Sources', list({ label: 'Feed sources', select: false, cols: [{ label: 'Source', w: 'minmax(0,1.4fr)', m: 'title' }, { label: 'State', w: '100px', m: 'status' }, { label: 'Failures', w: '80px' }, { label: 'Last success', w: '190px', m: 'meta' }, { label: 'Next poll', w: '190px', m: 'meta' }],
    rows: SOURCES.map(([name, backend, state, fails, last, next]) => ({ cells: [two(name, backend), badge(state, state === 'Holding' ? 'danger' : state === 'Due' ? 'soft' : 'line'), `${lab('Failures ')}${fails}`, `${lab('Last success ')}${last}`, `${lab('Next poll ')}${next}`] })) })),
  sec('Releases', [
    toolbar('Search or filter releases…', { filters: [btn('Decision', { v: 'outline', icon: 'layers' }), btn('Newest first', { v: 'outline', icon: 'arrow-up-down' })] }),
    list({ label: 'Feed items', select: false, cols: [{ label: 'Release', w: 'minmax(0,2.2fr)', m: 'title' }, { label: 'Matched title', w: 'minmax(0,1.3fr)', m: 'subtitle' }, { label: 'Score', w: '70px', end: true }, { label: 'Decision', w: '140px', m: 'status' }, { label: 'First seen', w: '90px' }],
      rows: ITEMS.map(([title, indexer, size, match, score, key, seen]) => ({ cells: [two(title, `${indexer} · ${size}`), match, `${lab('Score ')}${score}`, decision(key), `${lab('Seen ')}${seen}`] })) }),
    pager(6),
  ]),
]);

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

const PROPOSALS = [
  ['The Circus (1928)', 'alex', 'Set watched', 'remote_completed', 'Completed', '10/1/2026, 5:31 PM'],
  ['The Exploits of Elaine S01E03', 'sam', 'Save progress', 'remote_in_progress', '12m 40s of 28m 5s', '10/1/2026, 4:02 PM'],
  ['The Lost World (1925)', 'sam', 'Clear progress', 'remote_unplayed', '0s', '10/1/2026, 3:20 PM'],
  ['The General (1926)', 'casey', 'Skip', 'manual_watch_state', '—', '9/30/2026, 9:15 PM'],
  ['The Lightning Raider S01E02', 'alex', 'Skip', 'local_newer', '4m 2s of 27m 50s', '9/30/2026, 8:40 PM'],
];
const QUARANTINE = [
  ['The Phantom of the Opera (1925)', 'casey', 'no_playable_file', 'The title has no imported file.'],
  ['The Exploits of Elaine S01E09–E10', 'sam', 'multi_episode', 'The item covers more than one episode.'],
  ['The Circus (1928)', 'alex', 'ambiguous_matches', 'More than one title fits.'],
  ['The Lost World (1925)', 'alex', 'clock_skew', 'The remote date is more than 1 hour in the future.'],
];
const user = (name) => `${name}@film.test`;
const syncReview = () => status('Viewing Sync', [
  note('Dry run. MiraMedia changes no progress and no watched state. These are the changes that a later write stage could make.'),
  facts([['Connector', 'Jellyfin'], ['Last run', '10/1/2026, 5:57:00 PM'], ['Mode', 'Dry run']]),
  stats([stat('Events', '009', 'Seen in the last run'), stat('Proposed', '003', 'Changes to progress or watched state'), stat('Skipped', '002', 'Nothing to change'), stat('Quarantined', '004', 'Not matched or not trusted')]),
  sec('Proposed changes', list({ label: 'Proposed changes', select: false, cols: [{ label: 'Title', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Action', w: 'minmax(0,1.3fr)', m: 'subtitle' }, { label: 'Remote position', w: '160px' }, { label: 'Remote date', w: '150px', m: 'meta' }],
    rows: PROPOSALS.map(([title, who, action, reason, pos, at]) => ({ cells: [two(title, user(who)), two(action, reason), `${lab('Position ')}${pos}`, `${lab('Remote date ')}${at}`] })) })),
  sec('Quarantined items', list({ label: 'Quarantined items', select: false, cols: [{ label: 'Item', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Reason', w: '180px', m: 'status' }, { label: 'Detail', w: 'minmax(0,2fr)', m: 'subtitle' }],
    rows: QUARANTINE.map(([title, who, reason, text]) => ({ cells: [two(title, user(who)), badge(reason, 'line'), text] })) })),
  tiny('A quarantined item is a report. It is not retried or resolved.'),
]);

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

/* ---------- Notifications and webhook ---------- */
const INBOX = [
  ['Unread', [['Your request for The Phantom of the Opera (1925) was approved.', 'You', '10/1/2026, 4:53:00 PM'], ['The Circus (1928) is ready to watch.', 'Everyone', '10/1/2026, 5:55:00 PM'], ['Version 1.2.1 is available.', 'Admins', '10/1/2026, 4:10:00 PM']]],
  ['Read', [['The Exploits of Elaine S01E06 was imported.', 'Everyone', '10/1/2026, 3:15:00 PM'], ['The Great Train Robbery (1903) is ready to watch.', 'Everyone', '9/30/2026, 9:38:00 PM']]],
];
const inbox = (unread) => (m) => ({ cls: unread ? '' : 'pl-read', cells: [`<span class="pl-msg">${unread ? '<i class="pl-dot" role="img" aria-label="Unread"></i>' : ''}${two(m[0], m[2])}</span>`, badge(m[1], m[1] === 'You' ? 'solid' : 'line')], actions: [small(unread ? 'Mark read' : 'Mark unread', unread ? 'check' : 'undo-2'), small('Delete', 'trash-2')] });
const DESTINATIONS = [['Email', 'Adapter accepted', 'Enabled'], ['Gotify', 'Disabled in settings', 'Disabled'], ['ntfy', 'Disabled in settings', 'Disabled'], ['Pushover', 'Disabled in settings', 'Disabled']];
const myNotifications = () => app('Notifications', '', [['Notifications']], [
  toolbar('Search or filter notifications…', { filters: [btn('Status', { v: 'outline', icon: 'layers' })], actions: [btn('Mark all read', { v: 'secondary', icon: 'check-check' })] }),
  tiny('Read and delete change only your own list. New messages appear without a reload.'),
  list({ label: 'Notifications', cols: [{ label: 'Message', w: 'minmax(0,1fr)', m: 'title' }, { label: 'For', w: '110px', m: 'status' }], actionsW: '88px', groups: INBOX.map(([label, rows]) => ({ label, rows: rows.map(inbox(label === 'Unread')) })) }),
  pager(5),
  card({ title: 'External destinations', desc: 'An administrator sets these in Settings. Each message is sent once to a destination, whatever the number of users.', body: DESTINATIONS.map(([name, text, state]) => row(two(name, text), badge(state, state === 'Enabled' ? 'solid' : 'soft'))) }),
]);

const webhook = () => settings('Notifications', 'Settings', [
  card({ title: 'Notification Settings', desc: 'Shared settings applied to all notification providers.', body: [T('Subject Prefix', '', 'Optional. Prepended to every external notification title. Empty = no prefix.', '[MiraMedia]')] }),
  card({ title: 'Pushover', action: `${btn('Test connection', { v: 'outline', icon: 'flask-conical', size: 'sm' })}${toggle('Pushover')}`, body: [fields([T('API Key', '', '', 'unchanged'), T('User Key', '', '', 'unchanged')])] }),
  card({ title: 'Webhook', desc: 'Sends each notification as a signed JSON message to one URL.', action: `${btn('Test connection', { v: 'outline', icon: 'flask-conical', size: 'sm' })}${toggle('Webhook', true)}`, body: [
    T('URL', 'https://hooks.example.org/miramedia', 'Must be https. A user name or password in the URL is refused.'),
    T('Signing secret', '', 'Optional. Signs each message with HMAC-SHA256. The secret is never shown again.', 'unchanged').replace('type="text"', 'type="password"'),
    switchRow('Allow private network', 'Let the webhook reach addresses on your own network, for example Home Assistant.'),
    switchRow('Allow insecure transport', 'Accept http:// URLs. Use only on a network that you trust.'),
    note('The webhook answered 200 in 214 ms.', { v: 'ok', title: 'Test message sent' }),
  ] }),
]);

/* ---------- Storage repairs and recovery ---------- */
const FILES = [['The Great Train Robbery', 'Movie', 'Corrupt', 'sd'], ['The Exploits of Elaine S01E01', 'Show', 'Healthy', 'hd'], ['The Lightning Raider S01E01', 'Show', 'Healthy', 'hd'], ['The Circus', 'Movie', 'Healthy', 'fullhd'], ['The Master Mystery S01E01', 'Show', 'Healthy', 'fullhd']];
const storageBody = () => [
  tiny('Integrity audit on · interval 168h'),
  card({ title: 'Library', desc: code('/media'), body: ['<p>68 GB free · 32 GB of 100 GB</p>', '<p class="num">32% used</p>', '<div class="progress" role="progressbar" aria-label="32% used" aria-valuenow="32" aria-valuemin="0" aria-valuemax="100"><i style="width:32%"></i></div>'] }),
  stats([stat('Corrupt', 1, 'SHA1 mismatch stamps'), stat('Orphaned', 0, 'Ghost failed rows'), stat('Pending', 0, 'Acquisition recovery'), stat('Unknown', 0, 'Not yet hashed'), stat('Healthy', 4, '4 imported')]).replace('class="stats"', 'class="stats pl-n3"'),
  toolbar('Search titles or episodes…', { count: 0 }),
  list({ label: 'Imported files', select: false, actionsW: '96px', cols: [{ label: 'Title', w: 'minmax(0,3fr)', m: 'title' }, { label: 'Type', w: '80px' }, { label: 'State', w: '100px', m: 'status' }, { label: 'Quality', w: '90px' }],
    rows: FILES.map(([title, kind, state, q]) => ({ cells: [title, badge(kind, 'line'), badge(state, state === 'Corrupt' ? 'danger' : 'solid'), badge(q, 'line')], actions: state === 'Corrupt' ? [btn('Repair', { v: 'outline', size: 'sm', icon: 'wrench' })] : [] })) }),
  pager(5),
];
const repair = () => dialog({
  title: 'Dismiss mismatch', desc: 'The Great Train Robbery (1903).webm', w: 520,
  body: [
    facts([['Stored SHA1', code('9f2c4e1a…b7d04c11')], ['On disk now', code('3b7d88c0…5a1e02c9')], ['Checked', '10/1/2026, 6:02:00 PM']]),
    note('The file changed after the last audit. Dismissing clears the mismatch mark and keeps the stored SHA1. The next audit can set the mark again.', { v: 'warn', title: 'The check still finds a difference' }),
    tiny('MiraMedia records who did this, when, and the result.'),
  ],
  foot: [btn('Check again', { v: 'ghost', icon: 'refresh-cw' }), cancel, btn('Dismiss mismatch')],
});

const step = ([title, cmd]) => `<li><div class="pl-step-h"><b>${title}</b>${small('Copy command', 'copy')}</div><pre>${cmd}</pre></li>`;
const BACKUP = [['Stop the API', 'docker compose stop api'], ['Dump the database', 'docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/miramedia.dump'], ['Copy the dump and write a checksum', 'docker compose cp db:/tmp/miramedia.dump ./backup/postgres/miramedia.dump\nsha256sum ./backup/postgres/miramedia.dump > ./backup/sha256sums'], ['Start the API', 'docker compose start api']];
const RESTORE = [['Start an empty database', 'docker compose up -d db'], ['Restore the dump', 'docker compose cp ./backup/postgres/miramedia.dump db:/tmp/miramedia.dump\ndocker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists /tmp/miramedia.dump'], ['Start the API. It migrates the schema.', 'docker compose up -d api']];
const COMPONENTS = [['PostgreSQL dump', 'postgres/miramedia.dump', 'Required'], ['config.toml', 'config/config.toml', 'Required'], ['Media folders', '/data/shows, /data/movies', 'Not included'], ['Download resume data', 'data/torrents/.resume_data/', 'Optional'], ['Image cache', './images', 'Optional']];
const recovery = () => status('Recovery', [
  note('MiraMedia makes no backup. It gives you the commands and a report of your setup. Media files are not in the database dump.'),
  card({ title: 'Recovery report', desc: 'No secrets. Keep it next to your backup.', action: `${btn('Copy', { v: 'outline', icon: 'copy', size: 'sm' })}${btn('Download', { v: 'outline', icon: 'download', size: 'sm' })}`, body: [
    facts([['Version', '1.2.0'], ['Image', mono('ghcr.io/miramedia-app/miramedia:1.2.0')], ['Schema revision', mono('k9f0a1b2c3d4')], ['Restore needs', 'The same revision']]),
    list({ label: 'Components', select: false, cols: [{ label: 'Component', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Needed', w: '130px', m: 'status' }], rows: COMPONENTS.map(([name, path, need]) => ({ cells: [two(name, path), badge(need, need === 'Required' ? 'solid' : need === 'Optional' ? 'line' : 'danger')] })) }),
  ] }),
  card({ title: 'Back up', desc: 'Run these on the host that runs Docker Compose.', body: [`<ol class="pl-steps">${BACKUP.map(step).join('')}</ol>`] }),
  card({ title: 'Restore', desc: 'Use a new, empty database volume.', body: [`<ol class="pl-steps" style="--from:4">${RESTORE.map(step).join('')}</ol>`, note('A restore stops when the dump has a newer revision than the image. MiraMedia does not downgrade. Test a restore on a disposable database before you need it.', { v: 'warn' })] }),
]);

/* ---------- Sign-in, sessions, library access ---------- */
const authCard = (title, desc, ...body) => card({ title, desc, body, cls: 'auth-card' });
const secret = (label) => field(label, input({ type: 'password', label }));
const firstVisit = () => signinFrame({
  title: 'Create the administrator',
  body: authCard('Create the administrator', 'No account exists yet. The first account becomes the administrator.',
    `<form class="auth-form" onsubmit="return false">${field('Email', input({ placeholder: 'm@example.com', label: 'Email', type: 'email' }))}${secret('Password')}${secret('Confirm Password')}${btn('Create administrator', { cls: 'btn-wide', off: true })}<p class="hint">Sign-up stays closed after this step. An administrator can open it later in Settings.</p></form>`),
});

const SESSIONS = [['Firefox on macOS', 'This device', '10/1/2026, 5:58:00 PM', '10/1/2026, 5:58:00 PM'], ['Safari on iPhone', '', '9/29/2026, 8:10:00 PM', '10/1/2026, 3:12:00 PM'], ['Chrome on Windows', '', '9/21/2026, 7:45:00 PM', '9/28/2026, 9:02:00 PM']];
const sessions = () => app('My account', '', [['Account'], ['Settings']], [
  card({ title: 'Two-factor authentication', desc: 'Ask for a code from an authenticator app when you sign in.', action: badge('Off'), body: [
    `<div class="pl-enrol"><div class="pl-qr">${icon('qr-code')}<span class="sr-only">Setup code</span></div><div><p>Scan the code with an authenticator app. If you cannot scan it, type this setup key.</p><p>${code('JBSW Y3DP EHPK 3PXQ')}</p>${field('Code from the app', input({ placeholder: '123456', label: 'Code from the app' }), 'Enter the 6 digits that the app shows.')}</div></div>`,
  ], foot: [btn('Cancel', { v: 'outline' }), btn('Verify and turn on')] }),
  card({ title: 'Active sessions', desc: 'Devices that are signed in to your account.', action: btn('Sign out all other sessions', { v: 'outline', size: 'sm', icon: 'log-out' }), body: [
    list({ label: 'Active sessions', select: false, actionsW: '56px', cols: [{ label: 'Device', w: 'minmax(0,1.6fr)', m: 'title' }, { label: 'Last active', w: '170px', m: 'subtitle' }, { label: 'Signed in', w: '170px', m: 'meta' }, { label: 'Status', w: '120px', m: 'status' }],
      rows: SESSIONS.map(([device, here, since, last], i) => ({ cells: [device, `${lab('Active ')}${last}`, `${lab('Signed in ')}${since}`, here ? badge(here, 'solid') : ''], actions: i ? [small('Sign out', 'log-out')] : [] })) }),
  ] }),
]);

const check2 = (name, kind, on) => `<label class="pl-check">${check(name, on)}<span class="two"><b>${name}</b><small>${kind}</small></span></label>`;
const editAccess = () => dialog({
  title: 'Edit User', desc: "Update this user's credentials and permissions.", w: 520,
  body: [
    field('Email', input({ value: 'alex@film.test', label: 'Email' })),
    field('Password', input({ type: 'password', placeholder: 'Keep empty to not change the password', label: 'Password' })),
    `<div class="pl-group">${switchRow('Active', 'Account can sign in.', true)}${switchRow('Verified', 'Email address confirmed.', true)}${switchRow('Admin', 'Full administrative access.')}</div>`,
    switchRow('Limit libraries', 'Off: this user can stream and download from every library.', true),
    field('Libraries', `<div class="pl-checks">${check2('Serials', 'Show library', true)}${check2('Silent cinema', 'Movie library', false)}</div>`, 'Streams, downloads, and subtitles of other libraries are refused for this user. A new library stays hidden until you add it here.'),
  ],
  foot: [cancel, btn('Save')],
});

export default {
  discover: () => app('Discover', 'discover', [['Discover']], [tabs('Shows'), toolbar('Search for a show…', { count: 0, primary: btn('Search', { v: 'secondary', icon: 'search' }) }), section('Trending', mediaGrid(SHOWS.map((m) => posterCard(m, m.missing ? { action: 'Request', v: 'secondary' } : {}))))], { admin: false, extra: [['discover', 'Discover', 'compass']] }),
  collections: () => app('Collections', 'collections', [['Collections']], [toolbar('Search or filter collections…', { count: 0 }), `<ul class="pl-cards">${COLLECTIONS.map(collection).join('')}</ul>`, tiny('3 of 50 collections')], { extra: [['collections', 'Collections', 'bookmark']] }),
  'collection-rules': () => app('Movies', 'movies', [['Movies']], moviesBody(), { over: saveCollection() }),
  'saved-views': () => app('Torrents', 'torrents', [['Torrents']], [toolbar('Search or filter torrents…', { filters: [btn('Title A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Status', { v: 'outline', icon: 'layers' })], actions: [btn('Views', { v: 'outline', icon: 'bookmark' })], primary: btn('Add Torrent', { icon: 'plus', href: 'add-torrent.html' }) }), ...activity.torrents().body.slice(1)], { over: savedViews() }),
  'calendar-link': () => app('Upcoming', 'watchlists', [['Watchlists', 'watchlists'], ['Upcoming']], [upcomingBar, ...upcoming()], { over: calendarLink() }),
  upgrades,
  'release-feeds': releaseFeeds,
  'mirror-health': () => ({ ...system.mirrors(), over: mirrorHealth() }),
  'flagged-release': () => onMovie('Search releases', searchDialog({ rows: [release(FLAGGED, '1080p', '0.48GB', 17, 290, download), release('The Great Train Robbery (1903) 720p H.264', '720p', '0.26GB', 8, 210, download)] }) + flaggedConfirm()),
  usenet: () => onMovie('Search releases', usenet()),
  'my-notifications': myNotifications,
  webhook,
  'sync-review': syncReview,
  'storage-repair': () => status('Storage', storageBody(), repair()),
  recovery,
  'first-visit': firstVisit,
  sessions,
  'user-access': () => ({ ...system.users(), over: editAccess() }),
};
