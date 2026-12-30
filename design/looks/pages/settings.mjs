// Settings: one page per tab. Each tab is a list of cards, [title, description, body, action], drawn by cards().
import { badge, btn, card, code, dialog, field, fields, icon, input, list, note, select, sideTabs, switchRow, toggle, toolbar, facts } from '../parts.mjs';

const T = (label, value = '', hint = '', { ph = '', type = 'text' } = {}) => field(label, input({ value, label, placeholder: ph, type }), hint);
const N = (label, value = '', hint = '') => T(label, value, hint, { type: 'number' });
const S = (label, value, hint = '', muted = false) => field(label, select(value, { label, muted }), hint);
const g = (...items) => fields(items);
const row = (title, hint, on = false, off = false) => `<div class="set-row"><div><p class="switch-t">${title}</p>${hint ? `<p class="hint">${hint}</p>` : ''}</div>${toggle(title, on, off)}</div>`;
const inline = (control, label) => `<label class="set-inline">${control}<span>${label}</span></label>`;
const test = (title, on = false) => `${btn('Test connection', { v: 'outline', icon: 'flask-conical', size: 'sm' })}${toggle(title, on)}`;
const box = (title, hint, body = [], action = '') => `<section class="set-box"><div class="set-box-h"><div><h3 class="switch-t">${title}</h3>${hint ? `<p class="hint">${hint}</p>` : ''}</div>${action ? `<div class="card-a">${action}</div>` : ''}</div>${body.join('')}</section>`;
const plain = (body) => `<section class="set-box">${body.join('')}</section>`;
const head = (text) => `<h3 class="set-h">${text}</h3>`;
const cards = (items) => items.map(([title, desc, body = [], action]) => card({ title, desc, action, body: body.length ? body : undefined })).join('');
const prefixed = (label, base, value, ph, hint) => field(label, `<div class="pre"><span class="mono">${base}</span>${input({ value, label, placeholder: ph })}</div>`, hint);
const langs = (label = 'Desired Languages') => field(label, `<div class="input tagbox"><span class="badge badge-soft">English <span class="mono">EN</span><button type="button" class="tag-x" aria-label="Remove English">${icon('x')}</button></span><input aria-label="Add a language" placeholder="Add a language"></div>`);
const add = (label) => btn(label, { v: 'outline', icon: 'plus', size: 'sm', cls: 'set-add' });

const rule = (name, words, ph, score, { move, first, last, on = true, nph = 'Rule name' } = {}) => `<div class="rule${move ? ' has-mv' : ''}">${move ? `<span class="rule-mv">${btn('Move up', { v: 'ghost', icon: 'chevron-up', only: true, size: 'sm', off: first })}${btn('Move down', { v: 'ghost', icon: 'chevron-down', only: true, size: 'sm', off: last })}</span>` : ''}${input({ value: name, label: nph, cls: 'r-name' })}${input({ value: words, placeholder: ph, label: 'Keywords', cls: 'r-kw' })}${input({ value: score, type: 'number', label: 'Score', cls: 'r-score' })}<label class="set-inline r-on">${toggle('Enabled', on)}<span>Enabled</span></label>${btn('Delete', { v: 'ghost', icon: 'trash-2', only: true, size: 'sm', cls: 'r-del' })}</div>`;
const rules = (items, ph, o) => items.map(([n, w, s], i) => rule(n, w, ph, s, { ...o, first: i === 0, last: i === items.length - 1 })).join('');
const libRow = (name, path, { fixed = false, label }) => `<div class="lib${fixed ? '' : ' has-mv'}">${fixed ? '' : `<span class="rule-mv">${btn('Move up', { v: 'ghost', icon: 'chevron-up', only: true, size: 'sm' })}${btn('Move down', { v: 'ghost', icon: 'chevron-down', only: true, size: 'sm' })}</span>`}${input({ value: name, label: 'Name', off: fixed, cls: 'r-name' })}${input({ value: path, label: fixed ? `Default ${label} directory` : 'Path', cls: 'r-kw' })}${fixed ? '' : btn('Delete', { v: 'ghost', icon: 'trash-2', only: true, size: 'sm', cls: 'r-del' })}</div>`;

const TOKENS = [
  ['Show &amp; movie folders', 'show_folder_format, movie_folder_format', [['{title}', 'Media title. Use {movie_title} or {show_title} as aliases inside their file format.'], ['{year}', 'Release year. Empty for shows without a known premiere year.'], ['{imdb_id}', 'Raw IMDb ID (tt1234567). Empty if not resolved.'], ['{provider}', 'Metadata source that supplied this item: imdb, tmdb, or tvdb.'], ['{provider_id}', "That provider's own ID for the item (e.g. 12345), stringified."], ['{provider_tag}', 'Preferred bracketed IMDb tag, e.g. [imdb-tt1234567]. Falls back to [{provider}id-{provider_id}] when IMDb is missing.']]],
  ['Season folder', 'season_folder_format', [['{season_number}', 'Season number as integer (1, 2, 10).'], ['{season_number_00}', 'Zero-padded 2-digit season (01, 02, 10). Equivalent to {season_number:02d}.']]],
  ['Episode filename', 'episode_file_format', [['{show_title}', 'Show title.'], ['{season_number}', 'Season as integer.'], ['{season_number_00}', 'Zero-padded 2-digit season.'], ['{episode_number}', 'Episode as integer.'], ['{episode_number_00}', 'Zero-padded 2-digit episode.'], ['{year}', 'Show premiere year.'], ['{provider_tag}', 'Bracketed provider match ID (see folder tokens above).'], ['{quality}', 'Rendered quality label, e.g. 1080p, 4K. Empty for unknown.'], ['{variant}', 'User-entered variant (e.g. director-cut). Empty when none.'], ['{codec}', 'Normalised video codec (h264, h265, av1, ...). Empty when unknown.'], ['{hdr}', "Literal 'hdr' when the file is HDR, empty otherwise."], ['{source}', 'Normalised source (bluray, web, remux, hdtv, ...). Empty when unknown.'], ['{extra}', "Auto collision discriminator (e.g. '2', '3'). Empty in normal cases."], ['{suffix}', "Pre-formatted ' - 1080p [h265-director-cut]' style suffix combining quality + codec + variant + extra. Empty when none."]]],
  ['Movie filename', 'movie_file_format', [['{title} / {movie_title}', 'Movie title.'], ['{year}', 'Release year.'], ['{provider_tag}', 'Bracketed provider match ID (see folder tokens above).'], ['{quality}', 'Rendered quality label.'], ['{variant}', 'User-entered variant (e.g. director-cut).'], ['{codec}', 'Normalised video codec (h264, h265, av1, ...).'], ['{hdr}', "Literal 'hdr' or empty."], ['{source}', 'Normalised source (bluray, web, remux, ...).'], ['{extra}', "Auto collision discriminator (e.g. '2', '3')."], ['{suffix}', 'Pre-formatted quality/codec/variant/extra suffix.']]],
];
const tokens = () => `<div class="tokens">${head('Available tokens')}<p class="hint">Wrap a token in ${code('{...}')} to insert its value. Numeric tokens support Python format specs (e.g. ${code('{season_number:02d}')}).</p>${TOKENS.map(([title, key, items]) => `<div><p class="switch-t">${title}</p><p class="mono tiny">${key}</p><dl class="tok">${items.map(([t, d]) => `<dt class="mono">${t}</dt><dd class="tiny">${d}</dd>`).join('')}</dl></div>`).join('')}<p class="hint">Reserved/invalid path characters are stripped automatically. Empty renders fall back to the default template.</p></div>`;

const libraries = () => [
  ['Libraries', 'Named library roots for shows and movies.', [
    head('Show Libraries'), libRow('Default', '/shows', { fixed: true, label: 'show' }), libRow('Serials', '/shows/serials', {}), add('Add Show Library'),
    head('Movie Libraries'), libRow('Default', '/movies', { fixed: true, label: 'movie' }), libRow('Silent cinema', '/movies/silent', {}), add('Add Movie Library'),
  ]],
  ['Naming', 'Templates applied to newly imported files and folders. Invalid path characters are removed automatically.', [
    g(T('Show folder format', '{title} ({year}) {provider_tag}'), T('Season folder format', 'Season {season_number}')),
    T('Episode filename format', '{show_title} S{season_number:02d}E{episode_number:02d}{suffix}'),
    g(T('Movie folder format', '{title} ({year}) {provider_tag}'), T('Movie filename format', '{title} ({year}){suffix}')),
    '<hr>', tokens(),
  ]],
];
const prune = () => {
  const files = [['The Great Train Robbery (1903)', 'movie', '78 MB'], ['The Circus (1928)', 'movie', '1.0 GB']];
  return ['Prune Settings', 'Free disk space by deleting titles that match your rules. All files of a deleted title are deleted, including quality-upgrade extras. Deleted titles are marked skipped, so automatic downloads do not get them again.', [
    plain([row('Automatic Prune', 'Every night, check the library against the saved Rules and Deletion Triggers. Until Delete files is on, each run is only a preview and deletes nothing.'), row('Delete files', 'Permanently delete the files of selected titles. The recycle bin is off.', false, true), row('Notify after each run', '', true)]),
    box('Rules', 'A title can be deleted only when it matches every rule that is set. A rule set to 0 is off. With no rules set, nothing is deleted.', [
      g(row('Movies', 'Apply the rules to movies.', true), row('Episodes', 'Apply the rules to episodes.', true), N('Days since last watched', 90), N('Minimum play count', 0), N('Days since imported', 0), N('Days since release', 0), S('Watch rules must match for', 'All users', 'Uses MiraMedia watch history only.'), N('Wait before deleting (days)', 7, 'Extra days after a title first matches the rules.')),
    ]),
    box('Deletion Triggers', 'Choose what makes a run delete matching titles. Turn on at least one trigger. With both off, runs select nothing.', [row('Delete all matching titles', 'Each run deletes every title that matches the rules, up to the run limit.', true), row('Delete only when disk space is low', 'Delete matching titles from a disk only when its free space is below the minimum, until it reaches the target.')]),
    box('Protections', 'Titles set to Keep forever, titles that still have a download, and titles that are playing are never deleted.', [row('Keep the newest episode', 'Never delete the last episode of a show that is in the library.', true), row('Keep titles on custom lists', 'Never delete a title that is on a custom watchlist.', true), g(N('Maximum titles per run', 50), N('Days in the recycle bin', 0, '0 deletes files at once. Recycled files use disk space until the time ends or a disk is below the minimum free space.'), N('Delete replaced files after (days)', 0, 'Every night, delete an old file when a better copy exists for this number of days. 0 is off. Works also when Automatic Prune is off.'))]),
    box('Preview', '2 titles match the rules. The list shows up to 50 titles that the next run selects.', [
      toolbar('Search or filter…', { count: 0 }),
      list({ label: 'Prune preview', select: false, cols: [{ label: 'Title', w: 'minmax(0,2fr)', m: 'title' }, { label: 'Kind', w: '80px', m: 'status' }, { label: 'Size', w: '80px' }, { label: 'Reason', w: 'minmax(0,2fr)', m: 'subtitle' }], rows: files.map(([t, k, s]) => ({ cells: [t, badge(k, 'line'), s, 'Watched more than 90 days ago'] })) }),
      '<p class="muted">No prune runs yet.</p>',
    ], btn('Run now', { v: 'secondary', size: 'sm', off: true })),
    box('Replaced Files', 'A quality upgrade keeps the old file. This list shows each file that has a better copy. Files of titles set to Keep forever, files with a download, and files that somebody did not finish are not in the list.', [
      list({ label: 'Replaced files', select: false, cols: [{ label: 'Title', w: 'minmax(0,2fr)', m: 'title' }, { label: 'File', w: 'minmax(0,2fr)', m: 'subtitle' }, { label: 'Size', w: '80px' }, { label: '', w: '90px' }], rows: [['The Phantom of the Opera (1925)', '720p, replaced by 1080p', '900 MB'], ['The General (1926)', '480p, replaced by 1080p [h265]', '500 MB']].map((r) => ({ cells: [...r, btn('Delete', { v: 'outline', size: 'sm' })] })) }),
    ], btn('Delete 2 files (1.4 GB)', { v: 'outline', size: 'sm' }))].filter(Boolean),
  ];
};

const quality = (...a) => [['4K (UHD)', '', 400], ['1080p (Full HD)', '', 300], ['720p (HD)', '', 200], ['SD', '', 100]];
const scoreCards = () => [
  ['Score Settings', 'Global filters and bonuses applied to all torrent results.', [
    g(N('Minimum Seeders', 0, 'Reject torrents with fewer seeders (0 = no minimum)'), N('Maximum Seeders', 0, 'Reject torrents with more seeders (0 = no maximum)')), '<hr>',
    g(T('Preferred Languages', '', 'Boost score (+100) for titles matching these keywords', { ph: 'english, eng, ...' }), T('Rejected Languages', '', 'Heavily penalize (-10000) titles matching these keywords', { ph: 'french, german, ...' })), '<hr>',
    g(N('Min Size (MB)', 0, 'Reject results smaller than this. 0 = no minimum.'), N('Max Size (MB)', 0, 'Reject results larger than this. 0 = no maximum.')), '<hr>',
    g(N('Recency Bonus', 0), N('Recency Decay (days)', 30)),
  ]],
  ['Quality Rules', "Allowed qualities. List order sets dropdown display order and tie-breaks when a title matches multiple options. The score adds to a matched result's rank. Disabling an option excludes its torrents from matching AND removes it from per-show/movie dropdowns. At least one must be enabled.", [rules(quality(), '2160p, 4k, uhd, ...', { move: true, nph: 'Option name' }), add('Add Quality Option')]],
  ['Codec Rules', 'Allowed codecs. Same semantics as quality options. At least one must be enabled.', [rules([['H.265 (HEVC)', '', 300], ['H.264 (AVC)', '', 200], ['AV1', '', 100]], 'h265, hevc, x265, ...', { move: true, nph: 'Option name' }), add('Add Codec Option')]],
  ['Title Rules', 'Match keywords in torrent titles to adjust scores. Negative scores reject results.', [rules([['avoid_cam', '', -10000], ['avoid_exe', '', -10000]], 'keyword1, keyword2, ...'), add('Add Title Rule')]],
  ['Flag Rules', 'Match indexer flags (freeleech, nuked, etc.) to adjust scores.', [rules([['prefer_freeleech', 'freeleech, freeleech75', 100], ['reject_nuked', 'nuked', -10000]], 'freeleech, nuked, ...'), add('Add Flag Rule')]],
  ['Score Rulesets', 'Group rules and assign them to libraries. Use ALL_TV or ALL_MOVIES for broad targeting.', [
    `<div class="set-box"><div class="set-box-h">${input({ value: 'default', label: 'Ruleset name', cls: 'set-name' })}${btn('Delete', { v: 'ghost', icon: 'trash-2', only: true, size: 'sm' })}</div>${T('Libraries (comma-separated: ALL_TV, ALL_MOVIES, or library names)', 'ALL_TV, ALL_MOVIES')}<div class="field"><p class="field-l"><span>Rules (only selected rules are applied to searches)</span></p><div class="chips">${['avoid_cam', 'avoid_exe', 'prefer_freeleech', 'reject_nuked'].map((r) => `<button type="button" class="chip">${r}</button>`).join('')}</div></div></div>`,
    add('Add Ruleset'),
  ]],
];
const preview = () => card({ title: 'Score Preview', desc: 'Try a synthetic torrent against your current rules.', body: [
  T('Torrent title', 'The.Master.Mystery.1918.S01E01.1080p.H.264'),
  fields([T('Indexer flags (comma-separated)', '', '', { ph: 'freeleech, internal' }), T('Seeders', 20, '', { type: 'number' }), T('Age (days)', 3, '', { type: 'number' })], 3).replace('class="fields"', 'class="fields set-3"'),
  `<div class="line">${btn('Preview score', { v: 'outline', icon: 'flask-conical', size: 'sm' })}</div>`,
  '<p class="set-total">Total: <b>500</b></p><p class="switch-t">Matched (2)</p>',
  list({ label: 'Matched rules', select: false, cols: [{ label: 'Rule', w: 'minmax(0,1.4fr)', m: 'title' }, { label: 'Score', w: '64px', m: 'status' }, { label: 'Details', w: 'minmax(0,3fr)', m: 'subtitle' }], rows: [
    { cells: ['quality:1080p (Full HD)', '+300', `<span class="mono">keywords=['1080p', '1080i'] priority_index=1 score_modifier=300</span>`] },
    { cells: ['codec:H.264 (AVC)', '+200', `<span class="mono">keywords=['h264', 'avc', 'x264', 'h.264', 'x.264'] priority_index=1 score_modifier=200</span>`] },
  ] }),
  btn('Unmatched (9)', { v: 'ghost', icon: 'chevron-right', size: 'sm', cls: 'set-add' }),
] });

const free = [['Embedded Subtitles', 'Extracts subtitle tracks already inside the video file.'], ['Gestdown', 'Free TV subtitle provider.'], ['TVSubtitles', 'Free TV subtitle provider.'], ['YIFY Subtitles', 'Movie subtitles. Complements YTS indexer.'], ['SubtitleCat', 'Broad multi-language scraper. Movies and TV.'], ['Subf2m (Subscene)', 'Subscene successor. Large catalog, movies and TV.'], ['iSubtitles', 'Multi-language scraper. Movies and TV.'], ['My-Subs', 'Multi-language scraper. Movies and TV.']];
const account = (title, hint, body, tag = '') => box(`${title}${tag}`, hint, [g(...body)], toggle(title));
const url = (label, value) => `<div class="set-url"><div><p class="tiny">${label}</p>${code(value)}</div>${btn(`Copy ${label}`, { v: 'outline', icon: 'copy', only: true, size: 'sm' })}</div>`;

const TABS = [['General', 'set-general'], ['Updates', 'set-updates'], ['Metadata', 'set-metadata'], ['Torrents', 'set-torrents'], ['Indexers', 'set-indexers'], ['Scores', 'set-scores'], ['Subtitles', 'set-subtitles'], ['Imports', 'set-imports'], ['Libraries', 'set-libraries'], ['Playback', 'set-playback'], ['Encodes', 'set-encodes'], ['Viewing Sync', 'set-viewing-sync'], ['Watchlists', 'set-watchlists'], ['Requests', 'set-requests'], ['Notifications', 'set-notifications'], ['Authentication', 'set-authentication']];
const foot = `<p class="tiny set-foot">Saved values override ${code('config.toml')}. Fields with an ${badge('overridden', 'line')} badge differ from the file default — hover for the original or click the reset icon to revert. Changes apply immediately, no restart required.</p>`;
const bar = toolbar('Search settings…', { count: 0, actions: [btn('Export', { v: 'outline', icon: 'download' }), btn('Import', { v: 'outline', icon: 'upload' }), btn('Reset All', { v: 'outline', icon: 'rotate-ccw' }), '<i class="bar" aria-hidden="true"></i>'], primary: btn('Save', { v: 'secondary', icon: 'check', off: true, cls: 'set-save' }) });
const tab = (name, html) => () => ({ title: 'Settings', nav: 'set-general', crumbs: [['Dashboard', 'dashboard'], ['System', 'users'], ['Settings']], body: [bar, sideTabs(TABS, name, [html(), foot], 'Settings')] });

const resetAll = () => dialog({ title: 'Reset all settings?', desc: 'This will delete every setting saved here, including passwords and API keys, and discard unsaved changes. All settings return to the values from config.toml. This action cannot be undone.', foot: [btn('Cancel', { v: 'outline' }), btn('Reset All', { v: 'danger' })] });

const importFile = () => dialog({ title: 'Import settings?', desc: 'Replace deletes the settings saved here and uses only the file. Merge keeps them and adds the values of the file. Saved passwords and API keys stay, except when the address of their connection changes.', foot: [btn('Cancel', { v: 'outline' }), btn('Merge', { v: 'outline' }), btn('Replace', { v: 'danger' })] });

const pages = {
  'set-general': tab('General', () => cards([
    ['General Settings', 'App-wide configuration: public URL, allowed origins, retention, and developer mode.', [
      g(T('Frontend URL', 'https://cinema.example.org', 'Public URL the frontend is served from. Used in notification links and OIDC redirects.'), T('CORS URLs (comma-separated)', 'https://cinema.example.org', 'Browser origins allowed to call the API. Add LAN/remote URLs you load the UI from.'), S('Timezone', 'Server Default', 'Timezone used for air dates and for the encode window.', true), N('Log Retention (days)', 30, 'Activity log entries older than this are auto-deleted daily. 0 keeps all logs.')),
      switchRow('Development mode', 'Verbose logging and dev-only conveniences. Leave off in production.'),
    ]],
    ['Storage Paths', 'Directories used for images and torrent storage. Edit movie and show roots on Libraries.', [g(T('Image Directory', '/app/images'), T('Torrents Directory', '/data/torrents'))]],
    ['Cloudflare Bypass', `Shared by indexers, subtitle providers, and any future module. When enabled, it auto-activates whenever a request hits a Cloudflare challenge response. Pick a <strong>solver backend</strong> below to earn ${code('cf_clearance')} cookies; they're replayed via curl_cffi with a matching browser TLS fingerprint. When off, it is never invoked — no chromium, no resources consumed — and protected sites fail to fetch.`, [
      g(S('Backend Provider', 'Native', 'Runs Chromium on this host. Default — but a GPU-less NAS reports SwiftShader WebGL and gets flagged almost everywhere.'), T('Proxy', '', "Optional residential/mobile proxy for curl_cffi replay + the byparr/flaresolverr sidecars' own egress. Empty = direct.", { ph: 'scheme://[user:pass@]host:port' })), '<hr>',
      T('Browser Path', '', 'Path to a Chrome/Chromium binary. Leave empty for auto-detection. (Remote uses the browser on the remote host instead.)', { ph: 'Auto-detect' }),
      switchRow('Warm up browser on startup', 'Pre-launch chromium at boot so the first search skips the 5–8s cold-start. Turn off on memory-constrained hosts (idle chromium ≈ 150 MB).', true),
      g(N('Cookie TTL (seconds)', 1800, 'How long harvested CF sessions stay cached (default 15 min). Used by every backend that returns cookies.'), T('Impersonation Profile', 'chrome131', 'curl_cffi browser fingerprint used for replay (chrome120, chrome131, safari17, firefox133, etc).')),
      `<div class="field"><p class="field-l"><span>Timeouts (seconds)</span></p><p class="hint">A protected request runs in order: <strong>start browser</strong> (cold start only — normally already warm) → <strong>load page</strong> → if challenged, <strong>wait for challenge JS</strong> → <strong>solve &amp; recheck</strong>. Each value caps its own phase; the overall request budget is their sum (shown below). Increase them on slow NAS hardware.</p></div>`,
      fields([N('Browser Launch', 240, 'Wait for chromium to start up (warmup + first launch).'), N('Page Load', 150, 'Single page navigation (challenge page + direct fetch).'), N('Challenge Wait', 10, 'Time for Cloudflare challenge JS (Turnstile) to render before solving.'), N('Solve', 180, 'How long to keep attempting to solve + check for the cf_clearance cookie.')], 4).replace('class="fields"', 'class="fields set-4"'),
      `<div class="set-sum"><p class="tiny">Total request budget</p><p class="mono">240 + 150 + 10 + 180 = <b>580s</b></p><p class="tiny">launch + load + challenge + solve — the maximum a single protected request can take before giving up.</p></div>`,
    ], toggle('Cloudflare Bypass')],
  ])),
  'set-updates': tab('Updates', () => cards([
    ['Update Status', 'Current build, latest release, and manual check.', [facts([['Current version', '1.2.0'], ['Latest version', '1.2.0'], ['Last checked', '10/1/2026, 5:45:00 PM'], ['Repo', 'miramedia-app/miramedia']]), note('You are on the latest version.', { v: 'ok' }), `<div class="line">${btn('Check now', { v: 'outline', icon: 'refresh-cw', size: 'sm' })}</div>`]],
    ['Update Settings', 'How often we poll the upstream repo for new releases. Updates are applied on the host with Docker Compose.', [
      switchRow('Check for updates', 'When off, no background checks run and the status panel is static.', true),
      g(T('GitHub repo', 'miramedia-app/miramedia', '', { ph: 'owner/name' }), N('Check interval (hours)', 24), N('Cache TTL (seconds)', 3600, 'How long the upstream release lookup is cached before refetch.')),
      switchRow('Include pre-releases', 'Surface beta/RC tags instead of only stable releases.'), switchRow('Notify on new version', 'Send a notification through your configured channels when a newer version is detected.'),
    ]],
  ])),
  'set-metadata': tab('Metadata', () => cards([
    ['Metadata Settings', 'How often MiraMedia reads the metadata of each title again.', [g(N('Refresh Interval (hours)', 168))]],
    ['Native Metadata', 'Providers used to fetch show and movie metadata.', [
      row('TVmaze', 'Free source for shows that Cinemeta does not have. No API key required.', true).replace('set-row', 'set-row is-boxed'), row('Cinemeta', 'Free source for movies, shows, and trending lists. No API key required.', true).replace('set-row', 'set-row is-boxed'),
      box('TMDB', 'The Movie Database. Requires a free API key from <a class="link" href="https://www.themoviedb.org/settings/api">themoviedb.org</a>.', [T('API Key', '', '', { ph: 'Enter your TMDB API key' }), g(T('Default Language', 'en', '', { ph: 'en' }), T('Primary Languages (comma-separated)', '', '', { ph: 'e.g. no, sv' }))], test('TMDB')),
      box('TVDB', 'TheTVDB. Requires an API key from <a class="link" href="https://thetvdb.com/api-information">thetvdb.com</a>.', [T('API Key', '', '', { ph: 'Enter your TVDB API key' })], test('TVDB')),
    ]],
  ])),
  'set-torrents': tab('Torrents', () => cards([
    ['Torrent Settings', 'Storage, auto-download, and post-import behavior shared across all clients.', [
      prefixed('Completed Downloads', '/data/torrents/', '', '(empty = base only)', 'Where finished downloads live and MiraMedia imports from. Must match the save path your external client (qBit/Transmission/SAB) writes finished torrents to. Base path is the Torrents Directory configured on the General tab.'),
      prefixed('Incomplete Downloads (optional)', '/data/torrents/', 'incomplete', 'incomplete (empty = no split)', 'In-progress downloads land here. Used by the native client; external clients have their own incomplete folder setting. Leave empty to skip the split.'),
      switchRow('Cleanup after import', 'Remove torrents from the client after successful hardlink/import.', true), switchRow('Skip unneeded files', 'Download only videos, subtitles, and archives. Samples, images, text files, and programs stay out. A private tracker can count such a download as incomplete.'), switchRow('Continuous download', 'Auto-fetch missing episodes/movies on a schedule.', true), switchRow('Movie quality upgrades', 'Search for a better resolution of a movie that has a file. The old file stays. Needs continuous download.'), switchRow('Episode quality upgrades', 'Search for a better single-episode release of an episode that has a file. The old file stays. A title can have its own rule.'), switchRow('Upgrade codec and HDR', 'At the same resolution, also prefer HDR and then H.265 or AV1.'), switchRow('Replace lost files', 'Search again when an imported file is not on the disk any more. Block and replace a download when no file matches after 5 import attempts. Needs continuous download.'), switchRow('Auto-download specials', 'Search and download Season 0 specials.'),
      g(N('Auto-download interval (hours)', 1), N('Background import sweep (minutes)', 5, 'How often finished torrents are re-checked for import in the background. Manual import is unchanged. Reschedules without a restart.')),
      g(T('Webhook secret', '', 'Optional, 16 to 200 characters. MiraMedia looks for finished downloads each minute. An external client can start this check at once with a POST request to https://media.film.test/api/v1/torrents/client-finished and the secret in the header X-MiraMedia-Secret.', { ph: 'not set' })),
      switchRow('File integrity audit', 'Store SHA1 hashes on import and periodically verify files on disk.'),
    ]],
    ['Native Torrents', '', [g(N('Max Download Rate (KB/s, 0 = unlimited)'), N('Max Upload Rate (KB/s, 0 = unlimited)'))], toggle('Native Torrents', true)],
    ['qBittorrent', '', [g(T('Host', 'http://qbittorrent'), N('Port', 8080), T('Username'), T('Password', '', '', { ph: 'unchanged' }), T('Category Name', 'MiraMedia'), T('Category Save Path', '/downloads/miramedia'))], test('qBittorrent')],
    ['Transmission', '', [g(T('Host', 'localhost'), N('Port', 9091), T('Username'), T('Password', '', '', { ph: 'unchanged' }), T('RPC Path', '/transmission/rpc')), inline(toggle('HTTPS', true), 'HTTPS')], test('Transmission')],
    ['SABnzbd', '', [g(T('Host', 'http://localhost'), N('Port', 8080), T('API Key', '', '', { ph: 'unchanged' }), T('Base Path', '/api'))], test('SABnzbd')],
  ])),
  'set-indexers': tab('Indexers', () => cards([
    ['Indexer Settings', 'Shared settings applied to all indexer providers.', [g(N('Search result cache retention (days)', 7, 'Purges stale rows from the indexer query cache nightly. Lower values save database space; search re-fetches from indexers when needed.'), N('Timeout (seconds)', 60, 'HTTP timeout shared by Prowlarr, Jackett, and the native indexer.'))]],
    ['Release Feeds', 'Read the newest releases of the indexers and compare them with the library. The results are on the Release Feeds tab of the Status page.', [row('Read release feeds', 'Off by default. Without the next switch, MiraMedia only records what it would do.', true), row('Search at once for a match', 'Starts the automatic search of the title when a feed shows a suitable release. The search can download, with the same rules as the scheduled search. Applies only to titles with continuous download.'), g(N('Read interval (minutes)', 15, 'How often each feed is read. A feed that fails waits longer.'), N('Maximum age (days)', 2, 'Older releases are ignored.'))]],
    ['Native Indexers', '', [g(N('Max Concurrent Searches', 5)), row('Local release catalog', 'Keep public release details for up to seven days. Search shows read-only matches from the last 24 hours while it checks sites.', true), row('Index video file names', 'Include up to 20 video names from each inspected public release in local searches. Directory paths stay private.'), row('Torrent files on a private network', 'Permit torrent files from each private address that a site names. Turn this on only when you trust all sites, for example for a Torznab server on your network.')], toggle('Native Indexers', true)],
    ['Prowlarr', '', [g(T('URL'), T('API Key', '', '', { ph: 'unchanged' })), row('Prowlarr on a private network', 'Permit torrent files from the Prowlarr address when it is private. Other private addresses stay blocked.', true)], toggle('Prowlarr')],
    ['Jackett', '', [g(T('URL'), T('API Key', '', '', { ph: 'unchanged' })), row('Jackett on a private network', 'Permit torrent files from the Jackett address when it is private. Other private addresses stay blocked.', true)], toggle('Jackett')],
  ])),
  'set-scores': tab('Scores', () => cards(scoreCards()) + preview()),
  'set-subtitles': tab('Subtitles', () => cards([
    ['Subtitle Settings', 'Shared options for subtitles. Subtitles are active whenever any backend below (Native or Bazarr) is enabled.', [langs()]],
    ['Native Subtitles', 'Search and download subtitles automatically using subliminal', [
      g(N('Scan Interval (hours)', 6)), '<hr>', head('Free Providers'), ...free.map(([t, h]) => row(t, h, true).replace('set-row', 'set-row is-boxed')),
      head('Account-Based Providers'),
      account('OpenSubtitles.com', 'Best coverage for movies and TV. Requires a free account.', [T('Username'), T('Password', '', '', { ph: 'unchanged' })], ` ${badge('Recommended', 'line')}`),
      account('Addic7ed', 'TV subtitles. Requires account.', [T('Username'), T('Password', '', '', { ph: 'unchanged' })]),
      account('SubDL', 'Excellent coverage for movies and TV. Requires a free API key from subdl.com.', [T('API Key', '', '', { ph: 'unchanged' })]),
      account('Subsource', 'Large database, movies and TV. Requires a free API key from your subsource.net profile.', [T('API Key', '', '', { ph: 'unchanged' })]),
      head('Language-Specific Providers'), row('NapiProjekt', 'Polish subtitles.').replace('set-row', 'set-row is-boxed'), row('Subtis', 'Spanish movie subtitles.').replace('set-row', 'set-row is-boxed'), row('Subtitulamos', 'Spanish and Portuguese TV subtitles.').replace('set-row', 'set-row is-boxed'),
    ], toggle('Native Subtitles', true)],
    ['Bazarr Integration', 'Use an external Bazarr instance for subtitle management', [
      g(T('URL', '', '', { ph: 'http://localhost:6767' }), T('API Key', '', '', { ph: 'unchanged' })), '<hr>', head('Sonarr/Radarr Shim'),
      '<p class="hint">MiraMedia serves its library to Bazarr through a read-only Sonarr and Radarr compatibility API. Set a shim key here, then add MiraMedia to Bazarr as if it were Sonarr and Radarr.</p>',
      field('Shim API Key', `<div class="pre-end">${input({ label: 'Shim API Key', placeholder: 'unchanged' })}${btn('Generate', { v: 'outline', icon: 'refresh-cw' })}</div>`, 'Bazarr must send this key to reach the shim. Until it is set, the shim rejects every request with 401. Generating a new key breaks any Bazarr instance still using the old one.'),
      box('Set up in Bazarr', '', [url('Sonarr URL', 'https://demo.invalid/sonarr'), url('Radarr URL', 'https://demo.invalid/radarr'), '<p class="hint">In Bazarr, go to Settings → Sonarr and add a Sonarr with the URL above, then Settings → Radarr and add a Radarr with its URL. For both, use the shim API key as the API key. Bazarr will then list your shows and movies and download subtitles for them.</p>', "<p class=\"hint\">Bazarr must see your media at the same paths MiraMedia uses — mount your library into the Bazarr container at the identical path, or configure path mappings in Bazarr's Sonarr and Radarr settings. Otherwise Bazarr finds no files and writes subtitles nowhere useful.</p>"]),
    ], test('Bazarr Integration')],
  ])),
  'set-imports': tab('Imports', () => cards([
    ['Import Settings', 'How the library scanner matches and imports directories found in your library roots.', [
      switchRow('Automatic Library Scan', 'Periodically scan your library roots in the background and feed new directories into the Imports page. This does not change the Movies or Shows pages — detected items only appear under Imports.'),
      g(N('Scan interval (hours)', 6, 'Changing this reschedules the background scan without a restart.')),
      switchRow('Automatic Import on Scan', 'When enabled, the library scan creates (if needed) and imports the single highest-confidence match — existing library item or provider hit — without human review, as long as it clears the confidence threshold below.'),
      g(N('Minimum confidence to auto-import (0–1)', 0.9, 'Lower values import more aggressively but risk wrong matches. 0.9 is conservative; 1.0 requires an exact title + year match.')),
      switchRow('Provider Matching', 'When a scanned directory has no strong match against a tracked show/movie, query the metadata provider by the detected name and year and surface the hits as pickable candidates.', true),
      g(N('Max provider results per directory', 5), N('Auto-pick threshold (0–1)', 0.8, "When a scanned directory's top existing-library match meets this confidence, provider search is skipped. Default 0.8.")),
      `<div class="set-row is-boxed"><div><p class="switch-t">Scan Cache</p><p class="hint">Persisted output of the most recent library scans. Clear it to drop stale imported / failed rows left behind by prior runs and force the next scan to re-evaluate every directory from scratch.</p></div>${btn('Clear scan cache', { v: 'outline', size: 'sm' })}</div>`,
    ]],
  ])),
  'set-libraries': tab('Libraries', () => cards([...libraries(), prune()])),
  'set-playback': tab('Playback', () => cards([
    ['Playback Settings', 'In-browser playback, the HLS transcode cache, and resume rows.', [
      switchRow('Streaming', 'Allow playing media in the browser. When off, play buttons are hidden and stream endpoints are disabled.', true), switchRow('Continue Watching', 'In-progress movies and episodes on the dashboard. Disabling hides the row.', true),
      g(N('HLS cache max size (GB)', 0), N('HLS cache max age (days)', 0), N('Videos converted at the same time', 2, 'For files that the browser cannot play. 0 means no limit.')),
      switchRow('Downloads', 'Allow downloading media files from the player. Disabling hides the Download buttons and blocks download requests. Independent of Streaming.', true),
    ]],
  ])),
  'set-encodes': tab('Encodes', () => cards([
    ['Encode Settings', 'Target profile, schedule, and load for library encodes. Encodes are active when Native Encodes or Hardware Encodes is enabled. Matching files are left unchanged.', [
      g(S('Video codec', 'h264'), S('Audio codec', 'aac'), S('Container', 'mp4'), S('Maximum height', 'Keep source resolution')), '<p class="hint">Embedded subtitle tracks are not kept; sidecar subtitles are kept.</p>',
      switchRow('Re-encode HDR files', 'Include HDR sources in the queue. When off, HDR files are left unchanged.'), switchRow('Replace only if smaller', 'Keep the original file when the encoded output is not smaller.'),
      g(N('Maximum concurrent jobs', 1), N('Scan interval (hours)', 24), T('Window start'), T('Window end')),
      '<p class="hint">Use HH:MM for both window fields, or leave both empty to run at any time. The times use the Timezone setting on the General tab. Overnight windows are supported. A window ending does not stop running jobs.</p>',
    ]],
    ['Native Encodes', 'Off by default. When enabled, files that do not match the profile are queued and replaced after verification. The original library file is removed; torrent hardlinks keep their original bytes. ffmpeg must be on PATH (included in Docker).', [g(N('CRF (lower is higher quality and larger)', 20), S('Preset', 'medium'))], toggle('Enable Native Encodes', true)],
    ['Hardware Encodes', 'Encodes with a graphics processor. This is faster and needs less power, but the files are larger at the same quality. It replaces files in the same way as Native Encodes, and it is used when both are on. No job starts until a test encode works.', [g(S('Encoder', 'Intel or AMD (VAAPI)'), N('Quality (lower is better and larger)', 24)), T('Render device', '/dev/dri/renderD128', 'The container needs access to this device. See the guide for library encodes.'), switchRow('Low-power mode', 'Some Intel processors encode only in this mode, for example the N100.')], toggle('Enable Hardware Encodes')],
    ['Encode Preview', '', ['<p class="muted">Native encoding can stay off. This action does not encode, scan the queue, or change settings.</p>', '<p>Evaluated files (2)</p>', `<div class="line">${btn('Export CSV', { v: 'outline', icon: 'download' })}</div>`, '<p class="muted">Hard links: 2. A replacement does not free this space while another name keeps the file.</p>', '<p class="muted">Embedded subtitles: 3. An encode would not keep them.</p>'], btn('Preview encodes', { v: 'secondary', icon: 'eye' })],
    ['Compare Stored Reports', '', [
      note('This view does not show that the library matches, that file content is unchanged, that bytes will be saved, or that a policy change caused a difference.'), note('The comparison is unavailable. Difference counts are unknown.', { v: 'danger', icon: 'octagon-alert' }).replace('role="note"', 'role="alert"'),
      `<div class="line">${btn('Reload', { v: 'outline', size: 'sm' })}</div>`,
      g(S('First report', 'Select a stored report', '', true), S('Second report', 'Select a stored report', '', true)),
      `<div class="line">${btn('Swap', { v: 'outline', size: 'sm', off: true })}${btn('Cancel', { v: 'outline', size: 'sm', off: true })}${btn('Retry', { v: 'outline', size: 'sm', off: true })}</div>`, '<p class="muted">Select two stored reports.</p>',
    ]],
  ])),
  'set-viewing-sync': tab('Viewing Sync', () => cards([
    ['Viewing Sync', 'Read what your users played in Jellyfin, Emby, or Trakt.', [
      box('Write to MiraMedia', 'With both options off, a run only stores proposals and changes nothing in MiraMedia. After you turn on an option, the next run reads all plays again.', [
        switchRow('Import playback positions', 'Show titles that a user started elsewhere in Continue Watching. A newer position in MiraMedia stays.', true),
        switchRow('Import watched titles', 'Mark titles as watched. A state that a user set by hand stays. Prune can then select these titles, but it waits the full time first.'),
      ]),
      box('Jellyfin or Emby', 'Use an API key of the server. The servers have no read-only keys, so keep it private.', [
        g(S('Server', 'Jellyfin'), T('URL', 'http://jellyfin:8096'), T('API Key', '', '', { ph: 'unchanged' }), N('Interval (minutes)', 60, 'From 60 minutes, the interval is rounded down to full hours.'), N('Keep results (days)', 14, '0 keeps the results for 180 days.')),
        switchRow('Allow a private address', 'Permit an address in your own network.', true),
        switchRow('Allow HTTP', 'Without HTTPS, other devices in the network can read the API key.', true),
        switchRow('Send plays to the server', 'Write watched titles and playback positions from MiraMedia into Jellyfin. A newer play in Jellyfin stays. MiraMedia never marks a title as unplayed there.'),
        g(T('Webhook secret', '', 'Optional, 16 to 200 characters. Jellyfin can then start a run after each play. Send its messages to https://media.film.test/api/v1/viewing-sync/webhook with the secret in the header X-MiraMedia-Secret.', { ph: 'not set' })),
      ], btn('Test', { v: 'outline', icon: 'flask-conical', size: 'sm' })),
      box('Trakt', 'Each user connects an own Trakt account in My Account. MiraMedia only reads it.', [
        g(T('Client ID', '', 'Create an application at trakt.tv/oauth/applications and copy its client ID. Leave it empty to turn Trakt off.')),
      ]),
      box('Users', 'Select the MiraMedia account of each Jellyfin user. Each account can belong to one Jellyfin user only.', [
        g(S('Alex', 'alex@film.test'), S('Sam', 'sam@film.test')),
      ], btn('Load users', { v: 'outline', size: 'sm' })),
    ], toggle('Viewing Sync', true)],
    ['Results', 'What the runs found, the newest result first.', [
      `<p class="line">${badge('Success', 'line')}<span class="tiny">Jellyfin · 10/1/2026, 5:57:00 PM</span></p><p class="muted">2 of 2 users read · 9 plays · 5 matched · 4 without a match · 3 changes proposed · 2 written</p>`,
      list({ label: 'Proposals', select: false, cols: [{ label: 'Title', w: 'minmax(0,2fr)', m: 'title' }, { label: 'User', w: 'minmax(0,1.5fr)', m: 'subtitle' }, { label: 'Change', w: 'minmax(0,1.5fr)', m: 'meta' }, { label: 'Result', w: '120px', m: 'meta' }],
        rows: [['The Great Train Robbery', 'alex@film.test', 'Save the position', 'Written'], ['The Circus', 'sam@film.test', 'Mark as watched', 'Proposal only'], ['The Lightning Raider S01E02', 'alex@film.test', 'No change: MiraMedia is newer', 'Nothing to do']].map((cells) => ({ cells })) }),
    ], `<div class="line">${btn('Refresh', { v: 'outline', size: 'sm' })}${btn('Run now', { v: 'outline', size: 'sm' })}</div>`],
  ])),
  'set-watchlists': tab('Watchlists', () => cards([
    ['Watchlist Settings', 'Shared options for custom lists, Watch Next, and Upcoming. Watchlists are active whenever Native Watchlists below is enabled.', [
      switchRow('Auto-remove watched items', 'When a movie or episode is marked watched (or finishes playback), remove matching items from custom lists. Marking a whole show watched also removes show entries.'),
      g(N('Max lists per user', 0, '0 = unlimited.'), N('Max items per list', 0, '0 = unlimited.')),
    ]],
    ['Native Watchlists', 'Built-in custom lists, Watch Next, and Upcoming. No external service required. Disabling hides the Watchlists sidebar link.', [
      switchRow('Custom lists', 'User-created private lists on the Watchlists hub. Disabling hides Create list and Add to Watchlist.', true), switchRow('Watch Next', 'Next downloaded episode for each started show. Shown as a pinned hub card.', true), switchRow('Include Specials', 'When on, Watch Next includes season 0 / specials unless a request overrides it.'), switchRow('Include Shows Not Started', 'When on, Watch Next also shows the first episode of each show that a user never started. The newest imports are first, after the started shows.'),
      switchRow('Upcoming', 'Release schedule for tracked library items. Shown as a pinned hub card.', true), g(N('Default past days', 0), N('Default future days', 30)), '<p class="hint">Initial Upcoming date window when no range is chosen (e.g. today → +30).</p>',
    ], toggle('Native Watchlists', true)],
  ])),
  'set-requests': tab('Requests', () => cards([
    ['Request Settings', 'Shared options for media requests. Requests are active whenever any backend below (Native or Seerr) is enabled.', [switchRow('Auto-approve user requests', ''), g(N('Fulfill Interval (hours)', 2, 'How often the scheduler tries to fulfill approved requests.'), N('Open Requests per User', 100, 'A regular user can have at most this number of requests that are not complete. 0 means no limit.'))]],
    ['Native Requests', 'Built-in fulfillment via your configured indexers and torrent clients. No external service required.', [], toggle('Native Requests', true)],
    ['Seerr Integration', 'Forward requests to an existing Overseerr or Jellyseerr instance.', [g(T('URL', '', '', { ph: 'https://seerr.example.com' }), T('API Key', '', '', { ph: 'unchanged' }))], test('Seerr Integration')],
  ])),
  'set-notifications': tab('Notifications', () => cards([
    ['Notification Settings', 'Shared settings applied to all notification providers.', [T('Subject Prefix', '', 'Optional. Prepended to every external notification title. Empty = no prefix.', { ph: '[MiraMedia]' })]],
    ['Native Notifications', 'In-app notifications page and bell icon. Each user has an own inbox. Disabling hides the page and stops storing messages.', [g(N('Retention (days)', 30, 'Read notifications older than this are auto-deleted daily. Unread notifications are never deleted. 0 keeps all notifications.'))], toggle('Native Notifications', true)],
    ['Email', '', [g(T('SMTP Host'), N('SMTP Port'), T('SMTP User'), T('SMTP Password', '', '', { ph: 'unchanged' }), T('From Email')), inline(toggle('Use TLS', true), 'Use TLS'), `<div>${inline(toggle('Allow self-signed certificate'), 'Allow self-signed certificate')}<p class="hint">Skips the check of the certificate and the host name. The connection stays encrypted. Use it only for a mail server that you trust.</p></div>`, '<hr>', T('Recipient Emails (comma-separated)')], test('Email')],
    ['Gotify', '', [g(T('URL', '', '', { ph: 'https://gotify.example.com' }), T('API Key', '', '', { ph: 'unchanged' }))], test('Gotify')],
    ['ntfy', '', [T('URL', '', '', { ph: 'https://ntfy.sh/your-topic' })], test('ntfy')],
    ['Pushover', '', [g(T('API Key', '', '', { ph: 'unchanged' }), T('User Key', '', '', { ph: 'unchanged' }))], test('Pushover')],
    ['Webhook', 'Sends each notification as a JSON request to a URL that you select.', [g(T('URL', '', '', { ph: 'https://hooks.example.com/miramedia' }), T('Signing secret', '', 'Optional. MiraMedia signs each request with it, so that the receiver can check the sender.')), `<div>${inline(toggle('Allow an address in the local network'), 'Allow an address in the local network')}${inline(toggle('Allow http'), 'Allow http')}<p class="hint">With http, other devices on the network can read the message and its signature.</p></div>`], test('Webhook')],
  ])),
  'set-authentication': tab('Authentication', () => cards([
    ['Authentication Settings', 'Session and password reset configuration', [g(N('Session Lifetime (seconds)', 86400)), switchRow('Email Password Resets', '')]],
    ['OpenID Connect', 'Single sign-on via OpenID Connect provider', [
      `<div class="line set-between">${inline(toggle('Enabled'), 'Enabled')}${btn('Test connection', { v: 'outline', icon: 'flask-conical', size: 'sm' })}</div>`,
      g(T('Provider Name', 'OpenID', '', { ph: 'OAuth2' }), T('Client ID'), T('Client Secret', '', '', { ph: 'unchanged' }), T('Configuration Endpoint', '', '', { ph: 'https://example.com/.well-known/openid-configuration' })),
      g(T('Extra Scopes (comma-separated)', '', 'Requested in addition to openid, email and profile.', { ph: 'groups' }), T('Groups Claim', '', '', { ph: 'groups' })),
      T('Admin Groups (comma-separated)', '', 'Members become superusers when they log in with OpenID Connect; other OIDC users lose superuser. Leave empty to manage roles in System → Users only.', { ph: 'miramedia-admins' }),
      switchRow('Disable Password Login', 'Only OpenID Connect sign-in while the provider is active. If the provider fails to load, password login comes back.'),
    ]],
  ])),
};

export default { ...pages, 'set-reset': () => ({ ...pages['set-general'](), over: resetAll() }), 'set-import': () => ({ ...pages['set-general'](), over: importFile() }) };
