// Account, users, indexers, logs.
import { badge, btn, bulk, card, check, code, dialog, field, fields, input, list, more, pager, toggle, toolbar } from '../parts.mjs';
import { VIEWS, bar, sep, touch, wide } from './activity.mjs';

const status = (label) => badge(label, 'solid');
const name = (text) => `<span class="name">${text}</span>`;
const small = (label, glyph, off = false) => btn(label, { v: 'ghost', icon: glyph, only: true, size: 'sm', off });
const bulkBtn = (label, glyph, v = 'secondary') => btn(label, { v, icon: glyph, size: 'sm' });
const crumbs = (...rest) => [['Dashboard', 'dashboard'], ...rest];
const system = (titleText, nav, body, over = '') => ({ title: titleText, nav, crumbs: crumbs(['System'], [titleText]), body, over });

/* ---------- Account ---------- */
const panel = (heading, text, body) => `<section class="panel"><h3 class="panel-t">${heading}</h3><p class="muted">${text}</p>${body}</section>`;
const account = () => [
  card({
    title: 'Account', desc: 'Update your account email and password', action: btn('Save', { icon: 'check', off: true }),
    body: `<div class="panels">${[
      panel('Email', 'Update your account email address', fields([field('Current Email', input({ value: 'demo@film.test', off: true })), field('New Email', input({ placeholder: 'Leave empty to keep current email' }))])),
      panel('Password', 'Update your account password', fields([field('New Password', input({ type: 'password', placeholder: 'Enter new password' })), field('Confirm Password', input({ type: 'password', placeholder: 'Confirm new password' }))])),
      panel('Viewing activity', 'Clear watched status and playback progress. Your custom watchlists are not removed.', `<p>${btn('Delete', { v: 'danger', icon: 'trash-2' })}</p>`),
    ].join('')}</div>`,
  }),
  card({
    title: 'API Tokens', desc: `Personal access tokens for headless API use. Send as ${code('Authorization: Bearer mm_…')}. Choose scopes at creation — existing tokens without scopes no longer work after upgrade.`,
    action: btn('Add Token', { icon: 'plus' }), body: '<p class="muted">No API tokens yet.</p>',
  }),
];
const SCOPES = [
  ['library:read', 'Library read — catalog, queue, notifications'], ['library:write', 'Library write — add, skip, watchlists, requests'], ['downloads:write', 'Downloads write — search and start torrents'],
  ['playback:write', 'Playback write — own progress and watched state'], ['ops:read', 'Ops read — health details, logs, updates'], ['settings:write', 'Settings write — config and indexer CRUD'],
];
const apiToken = () => dialog({
  title: 'Create API Token', desc: 'Give the token a memorable name and select allowed scopes. The plaintext value is shown once after creation.',
  body: [
    field('Name', input({ value: 'Silent film catalog', placeholder: 'e.g. Home Assistant', label: 'Name' })),
    field('Scopes', `<ul class="scopes">${SCOPES.map(([scope, text], i) => `<li><label><input class="check" type="checkbox" aria-label="${scope}"${i ? '' : ' checked'}><span><code>${scope}</code><small>${text}</small></span></label></li>`).join('')}</ul>`),
    field('Expires (optional)', input({ type: 'datetime-local', label: 'Expires (optional)' }), 'Leave empty for a non-expiring token.'),
  ],
  foot: [btn('Cancel', { v: 'outline' }), btn('Create')],
});

/* ---------- Users ---------- */
const user = ([email, role, login, self]) => ({
  cls: self ? 'is-self' : '',
  cells: [`${name(email)}${self ? ` ${badge('You', 'line')}` : ''}`, badge(role, 'line'), `${touch('Last login ')}${login}`, badge('Verified', 'solid'), status('Active')],
  actions: self ? [] : [small('Send password reset', 'key-round'), small('Edit', 'pencil'), more()],
});
const USERS = [
  ['Admin', [['demo@film.test', 'Admin', '10/1/2026, 5:58:00 PM', true]]],
  ['User', [['alex@film.test', 'User', '10/1/2026, 5:35:00 PM'], ['casey@film.test', 'User', '9/30/2026, 7:00:00 PM'], ['sam@film.test', 'User', '10/1/2026, 3:00:00 PM']]],
];
const users = () => [
  toolbar('Search or filter users…', { filters: [btn('Email A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Role', { v: 'outline', icon: 'layers' }), VIEWS], actions: [sep, btn('Invite', { v: 'outline', icon: 'mail', href: 'invite-user.html' })], primary: btn('Add User', { icon: 'plus' }) }),
  bulk('Select all 4', [bulkBtn('Activate', 'power'), bulkBtn('Deactivate', 'power-off')]),
  list({
    label: 'Users',
    cols: [{ label: 'Email', w: 'minmax(0,1fr)', m: 'title' }, { label: 'Role', w: '88px' }, { label: 'Last login', w: '188px', m: 'subtitle' }, { label: 'Verified', w: '96px' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: USERS.map(([label, rows]) => ({ label, rows: rows.map(user) })),
  }),
  pager(4),
];
const rowbox = (rows) => `<div class="rowbox">${rows.map(([label, hint, on]) => `<div><div><p class="switch-t">${label}</p><p class="hint">${hint}</p></div>${toggle(label, on)}</div>`).join('')}</div>`;
const editUser = () => dialog({
  title: 'Edit User', desc: "Update this user's credentials and permissions.", w: 520,
  body: [
    field('Email', input({ placeholder: 'alex@film.test', label: 'Email' })),
    field('Password', input({ type: 'password', placeholder: 'Keep empty to not change the password', label: 'Password' })),
    rowbox([['Active', 'Account can sign in.', true], ['Verified', 'Email address confirmed.', true], ['Admin', 'Full administrative access.', false]]),
    '<p class="hint">With a limit, the user sees and plays only titles in the selected libraries, and cannot add titles directly.</p>',
    rowbox([['All movie libraries', '', false]]),
    `<div class="line"><label class="pick">${check('Default')}Default</label><label class="pick">${check('Silent cinema', true)}Silent cinema</label></div>`,
    rowbox([['All show libraries', '', true]]),
  ],
  foot: [btn('Cancel', { v: 'outline' }), btn('Save')],
});
const inviteUser = () => dialog({
  title: 'Invite User', desc: 'Creates a verified user with a random password. A password-reset email is sent only when password-reset email is enabled and sending succeeds.',
  body: [
    field('Email', input({ type: 'email', placeholder: 'user@example.com', label: 'Email' })),
    `<div class="line between"><span class="field-l">Grant admin privileges</span>${toggle('Grant admin privileges')}</div>`,
  ],
  foot: [btn('Cancel', { v: 'outline' }), btn('Send Invite')],
});

/* ---------- Indexers ---------- */
const INDEXERS = [['Archive', 'archive', 10, ['Shows', 'Movies']], ['Serials', 'serials', 20, ['Shows']], ['Short films', 'short-films', 40, ['Movies']], ['Silent cinema', 'silent-cinema', 30, ['Movies']]];
const indexer = ([label, slug, priority, kinds]) => ({
  cells: [
    name(label),
    `${wide(`<span class="url">https://${slug}.example.org${small('Add mirror', 'link')}</span>`)}${touch(`${slug}.example.org`)}`,
    badge('Custom', 'line'),
    `${wide(`<span class="pri">P${priority}</span>`)}${touch(`Priority ${priority}`)}`,
    `${wide(`<span class="slots">${['Shows', 'Movies'].map((k) => (kinds.includes(k) ? badge(k, 'line') : '<span></span>')).join('')}</span>`)}${touch(kinds.join(' &amp; '))}`,
    badge(slug === 'serials' ? 'Review' : slug === 'silent-cinema' ? 'No matches' : 'Healthy', slug === 'serials' ? 'line' : 'solid'), status('Enabled'),
  ],
  actions: [small('Test', 'flask-conical'), small('Edit', 'pencil'), more()],
});
const indexers = () => [
  toolbar('Search or filter indexers…', { filters: [btn('Name A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Type', { v: 'outline', icon: 'layers' }), VIEWS], actions: [sep], primary: btn('Add Indexer', { icon: 'plus' }) }),
  bulk('Select all 4', [bulkBtn('Enable', 'power'), bulkBtn('Disable', 'power-off')]),
  list({
    label: 'Indexers',
    cols: [{ label: 'Name', w: '145px', m: 'title' }, { label: 'URL', w: 'minmax(0,1fr)', m: 'subtitle' }, { label: 'Type', w: '80px' }, { label: 'Priority', w: '80px' }, { label: 'Supports', w: '136px' }, { label: 'Health', w: '100px', m: 'health' }, { label: 'Status', w: '116px', m: 'status' }],
    groups: [{ label: 'Custom', rows: INDEXERS.map(indexer) }],
  }),
  pager(4),
];
const MIRRORS = [['archive.example.org', true, true, true], ['mirror-1.archive.example.org', false, true, true, 4], ['mirror-2.archive.example.org', false, false, false]];
const mirror = ([host, active, on, builtIn, fails], i) => `<div class="mirror${on ? '' : ' is-off'}"><span class="mirror-move">${small('Move up', 'chevron-up', !i)}${small('Move down', 'chevron-down', i === MIRRORS.length - 1)}</span><button type="button" class="mirror-url${active ? ' is-active' : ''}"><span>https://${host}</span></button>${fails ? `<span title="Last failure 10/1/2026, 5:41:00 PM">${badge(`Failing ×${fails}`, fails >= 3 ? 'danger' : 'soft', 'triangle-alert')}</span>` : ''}${builtIn ? badge('Built-in') : ''}${active ? status('Active') : toggle(on ? 'Disable mirror' : 'Enable mirror', on)}${btn('Delete mirror', { v: 'ghost', icon: 'x', only: true, size: 'sm', off: active || builtIn })}</div>`;
const mirrors = () => dialog({
  title: 'Manage Mirrors — Archive', desc: 'Reorder, enable, or disable mirrors. Only enabled mirrors are searched, in this order. The active mirror is tried first. Built-in mirrors can be disabled but not deleted.', w: 560,
  body: [...MIRRORS.map(mirror), `<div class="line nowrap">${input({ placeholder: 'https://mirror.example.com', label: 'New mirror' })}${btn('Add', { v: 'outline', icon: 'plus', off: true })}</div>`, '<p class="hint">After 3 failures in a row, a mirror is tried last for 5 minutes. It is never skipped. The marks show the searches since the server started.</p>'],
  foot: [btn('Cancel', { v: 'outline' }), btn('Save')],
});

/* ---------- Logs ---------- */
const LOGS = [
  ['2026-10-01T17:57:00.000Z', 'miramedia.viewing_sync.service', 'viewing_sync_summary'],
  ['2026-10-01T17:47:00.000Z', 'miramedia.feeds.service', 'feed_poll_ok'],
  ['2026-10-01T17:42:00.000Z', 'miramedia.feeds.service', 'feed_decision'],
  ['2026-10-01T17:37:00.000Z', 'miramedia.media_service', 'Auto-download: downloading The Circus (1928): The.Circus.1928.1080p.BluRay'],
  ['2026-10-01T17:32:00.000Z', 'miramedia.media_service', 'Quality upgrade: no better release of The Great Train Robbery in 3 result(s)'],
];
const EXTRA = '{\n  "indexer": "Archive",\n  "decision": "would_grab",\n  "score": 310,\n  "bound_media_id": "eee00000-0000-4000-8000-000000000010"\n}';
const logOpen = (message) => `<div class="log-open"><div class="line between"><p class="mono">${message}</p>${btn('Copy', { v: 'outline', icon: 'copy', size: 'sm' })}</div><p class="mono">Extra</p><pre>${EXTRA}</pre></div>`;
const logRow = (open) => ([time, module, message], i) => ({
  cls: open === i ? 'is-open' : '', open: open === i ? logOpen(message) : '',
  cells: [small(open === i ? 'Collapse row' : 'Expand row', open === i ? 'chevron-down' : 'chevron-right'), `<span class="mono muted log-c">${time}</span>`, badge('INFO', 'line', 'info'), `<span class="mono log-c">${module}</span>`, `<span class="mono log-c log-msg">${message}</span>`],
});
const logs = (open = -1) => [
  bar('Search or filter logs…', {
    filters: [btn('None', { v: 'outline', icon: 'layers' })], count: 0, pick: false,
    actions: [sep, btn('Tail', { v: 'outline', icon: 'play', mini: true }), btn('Refresh', { v: 'outline', icon: 'refresh-cw', mini: true }), btn('Export', { v: 'outline', icon: 'download', mini: true }), btn('Clear', { v: 'danger', icon: 'trash-2', mini: true, cls: 'btn-ring' })],
  }),
  list({
    label: 'Logs', select: false, scroll: true,
    cols: [{ label: '', w: '28px' }, { label: 'Timestamp', w: '188px' }, { label: 'Level', w: '100px' }, { label: 'Module', w: 'minmax(160px,.9fr)' }, { label: 'Message', w: 'minmax(220px,1.2fr)' }],
    rows: LOGS.map(logRow(open)),
  }),
  pager(6),
];

export default {
  account: () => ({ title: 'My account', nav: '', crumbs: crumbs(['Account'], ['Settings']), body: account() }),
  'api-token': () => ({ title: 'My account', nav: '', crumbs: crumbs(['Account'], ['Settings']), body: account(), over: apiToken() }),
  users: () => system('Users', 'users', users()),
  'edit-user': () => system('Users', 'users', users(), editUser()),
  'invite-user': () => system('Users', 'users', users(), inviteUser()),
  indexers: () => system('Indexers', 'indexers', indexers()),
  mirrors: () => system('Indexers', 'indexers', indexers(), mirrors()),
  logs: () => system('Logs', 'logs', logs()),
  'log-entry': () => system('Logs', 'logs', logs(3)),
};
