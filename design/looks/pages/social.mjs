// Social images in real pixels. Lines come from README.md and the 1.2.0 release commit. Colours come from the --art-* knobs in css/surfaces.css.
import { icon, mark, mediaGrid, posterCard, section, stat, stats } from '../parts.mjs';
import { VERSION, circus, elaine, general, houdini, phantom, pauline, raider, train, world } from '../library.mjs';

const TAGLINE = 'Modern management system for your media library';
const brand = (cls = '') => `<p class="art-brandrow ${cls}">${mark()}<b class="art-name">MiraMedia</b></p>`;
const cards = (list) => mediaGrid(list.map((m) => posterCard(m, { action: '' })));
const counts = [['Shows', '003'], ['Movies', '004'], ['Requests', '002'], ['Torrents', '003']];
/** The dashboard in a window: stats and one row of posters. */
const win = (w, h) => `<div class="art-win art-bleed" style="--ww:${w}px;--wh:${h}px"><div class="art-win-bar"><i></i><i></i><i></i><b>Dashboard</b></div><div class="art-win-b">${stats(counts.map(([l, v]) => stat(l, v)))}${section('Trending Movies', cards([general, phantom, circus, train]))}</div></div>`;
const TABS = [['house', 'Home', 1], ['tv', 'Shows'], ['clapperboard', 'Movies'], ['list-checks', 'Watchlists']];
/** The dashboard on a phone. */
const phone = (w = 300, h = 620, list = [general, circus, train, world]) => `<div class="art-phone" style="--pw:${w}px;--ph:${h}px"><div class="art-phone-s"><p class="art-phone-top">Dashboard</p><div class="art-phone-b">${stats(counts.slice(0, 2).map(([l, v]) => stat(l, v)))}${cards(list)}</div><nav class="art-phone-tabs" aria-label="Primary">${TABS.map(([i, l, on]) => `<span${on ? ' class="is-on"' : ''}>${icon(i)}${l}</span>`).join('')}</nav></div></div>`;
const posters = (list) => `<div class="art-posters" aria-hidden="true">${list.map((m) => `<img class="poster" src="${m.img}" alt="">`).join('')}</div>`;
const facts = (list) => `<ul class="art-facts">${list.map(([i, t]) => `<li>${icon(i)}${t}</li>`).join('')}</ul>`;
const page = (key, title, body) => [key, () => ({ title, area: 'social', body: `<main id="main" class="art art-${key}">${body}</main>` })];

const FACTS = [['server', 'Self-hosted, with no external services needed'], ['search', '16 torrent indexers preloaded'], ['tv', 'Shows and movies in one library']];
const RELEASE = [['folder-minus', 'Library prune with a preview'], ['film', 'A native ffmpeg encode queue'], ['key-round', 'Native passwords, sessions and API tokens'], ['activity', 'A Status page for storage, tasks and encodes']];

export default Object.fromEntries([
  page('github', 'GitHub social preview', `${mark()}<b class="art-name art-title-l">MiraMedia</b><p class="art-line art-line-l">${TAGLINE}</p>`),
  page('og', 'Link image', `<div class="art-copy">${brand()}<h1 class="art-title">${TAGLINE}</h1>${facts(FACTS.slice(0, 2))}</div>${win(540, 460)}`),
  page('readme', 'README header', `<div class="art-copy">${brand()}<p class="art-line art-line-m">${TAGLINE}</p></div>${posters([houdini, train, raider, general])}`),
  page('post', 'Square post', `${brand()}<h1 class="art-title-l">${TAGLINE}</h1>${win(900, 640)}`),
  page('portrait', 'Portrait post', `${brand()}<h1 class="art-title-l">${TAGLINE}</h1>${phone(400, 780, [general, circus, train, world, houdini, elaine])}`),
  page('story', 'Story', `<div class="art-copy">${brand()}<h1 class="art-title-l">${TAGLINE}</h1></div>${phone(480, 860, [general, circus, train, world, houdini, raider])}`),
  page('release', 'Release card', `<div class="art-copy">${brand()}<span class="art-ver">${VERSION}</span><h1 class="art-title-l">What is new</h1></div><ul class="art-features">${RELEASE.map(([i, t]) => `<li>${icon(i)}<span>${t}</span></li>`).join('')}</ul>`),
  page('cover-x', 'X cover', `<div class="art-copy">${brand()}<p class="art-line art-line-m">${TAGLINE}</p></div>${posters([train, houdini, general])}`),
  page('cover-linkedin', 'LinkedIn cover', `<div class="art-copy">${brand()}<p class="art-line art-line-m">${TAGLINE}</p></div>${posters([pauline, train, houdini])}`),
  page('avatar', 'Profile picture', mark()),
]);
