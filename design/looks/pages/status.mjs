// Status: storage, database, scheduled tasks, notification delivery, encodes, blocked releases, ignored imports, recovery.
import { badge, btn, card, code, facts, list, note, pager, progress, section, sheet, sideTabs, stat, stats, toolbar, two } from '../parts.mjs';

const TABS = [['Storage', 'storage'], ['Database', 'database'], ['Scheduled Tasks', 'tasks'], ['Notifications', 'notification-delivery'], ['Encodes', 'encode-status'], ['Release Feeds', 'release-feeds'], ['Blocked Releases', 'blocked-releases'], ['Ignored Imports', 'ignored-imports'], ['Recovery', 'recovery']];
const tab = (name, body) => () => ({ title: 'Status', nav: 'storage', crumbs: [['Dashboard', 'dashboard'], ['System', 'users'], ['Status']], body: sideTabs(TABS, name, body(), 'Status') });
const grid = (items, n) => stats(items).replace('class="stats"', `class="stats stats-n" style="--n:${n}"`);
const lines = (...text) => `<div class="status-text">${text.map((t) => `<p class="tiny">${t}</p>`).join('')}</div>`;
const sec = (title, body) => section(title, body).replace('<h2>', '<h2 class="is-sm">');
const search = (label) => toolbar(label, { count: 0 });
const fileRow = ([title, type, quality, state = 'Healthy']) => ({ cells: [title, badge(type, 'line'), badge(state, state === 'Missing' ? 'danger' : 'solid'), badge(quality, 'line')] });

const files = [['The Phantom of the Opera', 'Movie', 'fullhd', 'Missing'], ['The Great Train Robbery', 'Movie', 'sd'], ['The Exploits of Elaine S01E01', 'Show', 'hd'], ['The Lightning Raider S01E01', 'Show', 'hd'], ['The Circus', 'Movie', 'fullhd'], ['The Master Mystery S01E01', 'Show', 'fullhd']];
const tables = [['episode', '480 KB', '384 KB', '96 KB', 44], ['movie', '320 KB', '256 KB', '64 KB', 4], ['show', '160 KB', '128 KB', '32 KB', 3]];
const schedules = [['Auto Download Missing Episodes', 'Hourly', '0 * * * *'], ['Auto Download Missing Movies', 'Hourly', '0 * * * *'], ['Detect Finished Downloads', 'Every minute', '* * * * *'], ['Import All Movie Torrents', 'Every 5 minutes', '*/5 * * * *'], ['Import All Show Torrents', 'Every 5 minutes', '*/5 * * * *'], ['Jellyfin Viewing State Dry Run', 'Every 15 minutes', '*/15 * * * *'], ['Observe Release Feeds', 'Every 15 minutes', '*/15 * * * *']];
const workers = ['Tasks', 'Encode', 'Preview'];
const providers = [['Email', 'Adapter accepted', 'The adapter accepted a message within 15 minutes at the current settings revision.', ['Enabled and built on this server.', 'Last adapter result: Adapter accepted', 'Observed 10/1/2026, 5:56:00 PM (4m before the read)', 'Settings revision 1']], ...['Gotify', 'ntfy', 'Pushover', 'Webhook'].map((p) => [p, 'Disabled', 'No current adapter result.', ['Disabled in settings.', 'Last adapter result: —', 'Not observed']])];
const blocked = [['The General (1926) 480p', 'Blocked by user', '9/30/2026, 12:00:00 PM', '0000000000000000000000000000000000000001'], ['The Lost World (1925) 720p', 'No video files', '9/30/2026, 10:00:00 AM', '0000000000000000000000000000000000000002'], ['The Circus (1928) 720p', 'Blocked by user', '9/30/2026, 8:00:00 AM', '0000000000000000000000000000000000000003']];
const ignored = [['/movies/silent/Trailers', '10/1/2026, 5:50:00 AM'], ['/shows/serials/Extras', '10/1/2026, 2:50:00 AM'], ['/movies/silent/Outtakes', '9/30/2026, 11:50:00 PM']];
const DECISIONS = { would_grab: ['Match', 'solid'], already_have: ['Have it', 'soft'], drop_score: ['Rejected', 'soft'], unmatched: ['Not in library', 'soft'] };
const releases = [['The Phantom of the Opera 1925 1080p H.264', 'The Phantom of the Opera', 'would_grab', 310, '512 MB', '10/1/2026, 5:56:00 PM'], ['The Great Train Robbery 1903 720p H.264', 'The Great Train Robbery', 'already_have', 210, '266 MB', '10/1/2026, 5:41:00 PM'], ['The Circus 1928 480p', 'The Circus', 'drop_score', -40, '72 MB', '10/1/2026, 5:26:00 PM'], ['Public Domain Shorts Volume 4 720p', '', 'unmatched', '—', '390 MB', '10/1/2026, 5:11:00 PM']];

const step = ([title, cmd]) => `<li><div class="pl-step-h"><b>${title}</b>${btn(`Copy the command: ${title}`, { v: 'ghost', icon: 'copy', only: true, size: 'sm' })}</div><pre>${cmd}</pre></li>`;
const BACKUP = [['Stop MiraMedia. The database continues.', 'docker compose stop api'], ['Write the database to a file', 'mkdir -p backup\ndocker compose exec -T db sh -c \'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc\' > backup/miramedia.dump'], ['Copy the configuration and the Compose file', 'cp -R config docker-compose.yaml backup/'], ['Write the checksums', '(cd backup && sha256sum miramedia.dump config/config.toml > sha256sums)'], ['Start MiraMedia', 'docker compose start api']];
const RESTORE = [['Examine the files of the backup', '(cd backup && sha256sum -c sha256sums)'], ['Stop everything, and keep the old database folder', 'docker compose down\nmv postgres postgres-old'], ['Start an empty database', 'docker compose up -d --wait db'], ['Restore the database', 'docker compose exec -T db sh -c \'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --single-transaction\' < backup/miramedia.dump'], ['Put the configuration back and start MiraMedia', 'cp -R backup/config .\ndocker compose up -d']];
const NEED = { required: ['Necessary', 'solid'], own: ['Your own backup', 'danger'], optional: ['Optional', 'soft'] };
const COMPONENTS = [['Database', 'db/miramedia', 'required'], ['Configuration', '/app/config/config.toml', 'required'], ['Shows', '/data/shows', 'own'], ['Movies', '/data/movies', 'own'], ['Downloads that are not finished', '/data/torrents', 'optional'], ['Pictures', '/data/images', 'optional']];

const storage = tab('Storage', () => [
  lines('Integrity audit on · interval 168h'),
  card({ cls: 'status-lib', title: 'Library', desc: code('/media'), body: ['<p>68 GB free · 32 GB of 100 GB</p>', '<p class="tiny">32% used</p>'.replace('tiny', 'num'), progress(32, '32% used')] }),
  `<p class="chips">${badge('Serials · show', 'line')}${badge('Silent cinema · movie', 'line')}</p>`,
  grid([stat('Missing', 1, 'Checked 10/1/2026, 4:45:00 AM', 'imports.html'), stat('Corrupt', 0, 'SHA1 mismatch stamps', 'imports.html'), stat('Orphaned', 0, 'Ghost failed rows', 'imports.html'), `<div class="stat-link">${stat('Pending', 0, 'Acquisition recovery', 'imports.html')}${btn('Open Imports', { v: 'link', href: 'imports.html' })}</div>`, stat('Unknown', 0, 'Not yet hashed', 'imports.html'), stat('Healthy', 5, '6 imported', 'imports.html')], 3),
  `<div class="foot">${btn('Check files', { v: 'outline', size: 'sm', icon: 'search' })}<p class="tiny">A daily check looks for missing files. It ignores a library folder that is absent, empty, or not readable.</p></div>`,
  search('Search titles or episodes…'),
  list({ label: 'Imported files', select: false, cols: [{ label: 'Title', w: 'minmax(0,3fr)', m: 'title' }, { label: 'Type', w: '80px', m: 'meta' }, { label: 'State', w: '100px', m: 'status' }, { label: 'Quality', w: '90px' }], rows: files.map(fileRow) }),
  pager(6),
]);

const repair = () => sheet({ title: 'The Phantom of the Opera', desc: 'The condition of one library file. A repair never deletes a file.', body: [
  badge('Missing', 'danger'),
  facts([['Library', 'Silent cinema'], ['Quality', '1080p'], ['Variant', '—'], ['Import', 'imported'], ['Error', '—'], ['SHA1', '—'], ['Path', '—']]),
  btn('Remove record', { cls: 'btn-wide' }), btn('Open title', { v: 'outline', href: 'movie.html', cls: 'btn-wide' }), btn('Open Imports', { v: 'outline', href: 'imports.html', cls: 'btn-wide' }),
] });

export default {
  storage,
  'storage-repair': () => ({ ...storage(), over: repair() }),
  database: tab('Database', () => [
    '<p class="muted">miramedia@db:5432/miramedia · PostgreSQL 17.6</p>', lines('Server started 9/29/2026, 10:40:00 PM'),
    grid([stat('Database size', '56 MB', '100 max connections'), stat('Connections', 4, '1 active · 3 idle'), stat('Request pool', 5, '1 checked out · overflow 0'), stat('Background pool', 3, '0 checked out · overflow 0')], 3),
    search('Search tables…'),
    list({ label: 'Tables', select: false, scroll: true, cols: [{ label: 'Table', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Total', w: '96px', end: true }, { label: 'Data', w: '96px', end: true }, { label: 'Indexes', w: '96px', end: true }, { label: 'Rows', w: '72px', end: true }], rows: tables.map(([t, ...c]) => ({ cells: [`<span class="mono">${t}</span>`, ...c] })) }),
  ]),
  tasks: tab('Scheduled Tasks', () => [
    lines('Queue counts are waiting messages, and a heartbeat is an observation, not proof that every job succeeded.', 'Cron-scheduled background work. Interactive add-show / add-movie jobs are not listed.'),
    sec('Worker health', workers.map((w) => card({ cls: 'status-job', body: [`<div class="status-text"><p class="switch-t">${w}</p><p>Running. Last observation is within 45 seconds.</p><p class="tiny">Epoch 1</p><p class="tiny">Observed 10/1/2026, 5:59:48 PM</p></div>`] }))),
    sec('Queues', grid([stat('Background queue', 0, 'Waiting messages'), stat('Interactive queue', 0, 'Waiting messages')], 2)),
    sec('Registered schedules', [search('Search tasks…'), list({ label: 'Registered schedules', select: false, cols: [{ label: 'Task', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Schedule', w: 'minmax(0,1.2fr)', m: 'subtitle' }, { label: 'Cron', w: '120px' }, { label: 'Queued', w: '64px', end: true }, { label: 'Lane', w: '100px', m: 'status' }], rows: schedules.map(([t, s, c]) => ({ cells: [t, s, `<span class="mono">${c}</span>`, '0', badge('background', 'line')] })) })]),
  ]),
  'notification-delivery': tab('Notifications', () => [
    lines('A saved in-app notification is not an external delivery.', 'Adapter accepted means the provider took the message. It is not a read receipt.', 'A suppressed duplicate was not sent, so it is not a delivery.', 'Stale suppression is an old observation, not current suppression.'),
    sec('External providers', `<div class="status-grid">${providers.map(([t, s, text, more]) => card({ title: t, action: badge(s, s === 'Disabled' ? 'soft' : 'solid'), body: [`<div class="status-text"><p>${text}</p>${more.map((m) => `<p class="tiny">${m}</p>`).join('')}</div>`] })).join('')}</div>`),
    sec('Duplicate suppression', card({ title: 'Last suppressed duplicate', action: badge('Suppressed'), body: ['<div class="status-text"><p>A duplicate was suppressed within 15 minutes at the current settings revision.</p><p class="tiny">Observed 10/1/2026, 5:58:00 PM (2m before the read)</p></div>'] })),
    lines('Settings revision 1; this server 1.'),
  ]),
  'encode-status': tab('Encodes', () => [card({ title: 'Encodes', body: [
    facts([['Enabled', 'Yes'], ['Backend', 'native'], ['Paused', 'No'], ['In schedule window', 'Yes'], ['Encoder available', 'Yes'], ['Running / maximum', '1 / 1'], ['Pending', '3'], ['Bytes reclaimed', '1.0 GB']]).replace('<dl class="facts">', '<dl class="facts status-facts">'),
    '<h3 class="set-h">Running jobs</h3>', `<div class="status-job"><p>movie · 00000000-0000-0000-0002-000000000001</p>${progress(42, 'Encode progress for 00000000-0000-0000-0002-000000000001')}<p class="tiny">42.0% · 1.4x</p></div>`,
    '<h3 class="set-h">Recent failures</h3>', '<p class="muted">No recent failures.</p>',
  ] })]),
  'release-feeds': tab('Release Feeds', () => [
    '<p class="muted">Each feed is read every 15 minutes. MiraMedia only records what it would do.</p>',
    grid([stat('Releases', 224, 'Stored for 14 days'), stat('Matched titles', 5, '6 matching releases'), stat('Downloaded later', 4, '38 minutes after the match on average')], 3),
    sec('Feeds', `<div class="status-grid">${[['Archive', 'OK', 'Prowlarr · last read 10/1/2026, 5:56:00 PM'], ['EZTV', 'Failing', 'Native · last read 10/1/2026, 5:13:00 PM', 'HTTP 503, 2 in a row. Next try 6:28:00 PM']].map(([t, s, ...text]) => card({ title: t, action: badge(s, s === 'OK' ? 'soft' : 'danger'), body: [`<div class="status-text">${text.map((m) => `<p class="tiny">${m}</p>`).join('')}</div>`] })).join('')}</div>`),
    toolbar('Search releases…', { filters: [btn('Decision', { v: 'outline', icon: 'layers' })] }),
    list({ label: 'Feed releases', select: false, cols: [{ label: 'Release', w: 'minmax(0,1.6fr)', m: 'title' }, { label: 'Title', w: 'minmax(0,1fr)', m: 'subtitle' }, { label: 'Decision', w: '130px', m: 'status' }, { label: 'Score', w: '72px', m: 'meta' }, { label: 'Size', w: '80px' }, { label: 'Seen', w: '170px' }], rows: releases.map(([t, m, d, s, z, at]) => ({ cells: [t, m || '—', badge(...DECISIONS[d]), m ? btn(String(s), { v: 'link', href: 'diagnose.html', cls: 'tiny' }) : s, z, at] })) }),
    pager(4),
  ]),
  'blocked-releases': tab('Blocked Releases', () => [
    '<p class="muted">Releases on this list are refused when downloaded and skipped by automatic acquisition. Unblock a release to make it eligible again. This action does not start a search or download.</p>', '<p>Confirmed screening failures in the last 7 days<br><span class="muted">Archive · 1 of 8 unique selected releases</span></p>', search('Search blocked releases…'),
    `<div class="status-act">${list({ label: 'Blocked releases', select: false, cols: [{ label: 'Title', w: 'minmax(0,1.6fr)', m: 'title' }, { label: 'Reason', w: 'minmax(0,1fr)', m: 'subtitle' }, { label: 'Blocked', w: '170px' }, { label: 'Hash', w: 'minmax(0,1.8fr)' }], actionsW: '96px', rows: blocked.map(([t, r, d, h]) => ({ cells: [r === 'No video files' ? `${t}<br><small>Observed on Archive, Film catalog<br>Selected from Archive</small>` : t, r, d, `<span class="mono tiny hash">${h}</span>`], actions: [btn('Unblock', { v: 'outline', size: 'sm' })] })) })}</div>`,
  ]),
  'ignored-imports': tab('Ignored Imports', () => [
    '<p class="muted">Folders on this list are skipped by every library scan. After you stop ignoring a folder, it appears on the Imports page again after the next library scan. This action does not start a scan or import.</p>', search('Search ignored imports…'),
    `<div class="status-act">${list({ label: 'Ignored imports', select: false, actionsW: '120px', cols: [{ label: 'Path', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Ignored', w: '200px', m: 'subtitle' }], rows: ignored.map(([p, d]) => ({ cells: [`<span class="mono">${p}</span>`, d], actions: [btn('Stop ignoring', { v: 'outline', size: 'sm' })] })) })}</div>`,
  ]),
  recovery: tab('Recovery', () => [
    note('It tells you what to copy and gives you the commands. The database file does not contain your shows and movies. Make a backup of these folders with your own tool.', { title: 'MiraMedia makes no backup' }),
    card({ title: 'Recovery report', desc: 'It contains no secret values. Keep it together with your backup.', action: `${btn('Copy', { v: 'outline', icon: 'copy', size: 'sm' })}${btn('Download', { v: 'outline', icon: 'download', size: 'sm' })}`, body: [
      facts([['Version', '1.2.0'], ['Database revision', '<span class="mono">c4e7a19d5b62</span>'], ['Secrets in use', 'auth.token_secret, indexers.prowlarr.api_key']]),
      list({ label: 'Parts of a backup', select: false, cols: [{ label: 'Part', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Needed', w: '150px', m: 'status' }], rows: COMPONENTS.map(([name, path, need]) => ({ cells: [two(name, path), badge(...NEED[need])] })) }),
    ] }),
    card({ title: 'Back up', desc: 'Run these commands in the folder with your docker-compose.yaml file.', body: [`<ol class="pl-steps">${BACKUP.map(step).join('')}</ol>`] }),
    card({ title: 'Restore', desc: 'Use the same version of MiraMedia as the backup, or a newer one.', body: [`<ol class="pl-steps">${RESTORE.map(step).join('')}</ol>`] }),
  ]),
};
