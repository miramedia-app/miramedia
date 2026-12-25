// Watchlists, Watch Next, Upcoming and the menu of a phone.
import { circus, elaine, houdini, raider, train } from '../library.mjs';
import { btn, esc, hero, more, progress, shell, toolbar, two } from '../parts.mjs';
import { dashBody } from './library.mjs';

const thumb = (m) => `<img class="thumb" src="${m.img}" alt="Poster of ${esc(m.name)}" width="28" height="42">`;
const rowBtn = (label, name, extra = {}) => btn(label, { v: 'ghost', icon: name, only: true, size: 'sm', ...extra });
const crumbs = (...rest) => [['Dashboard', 'dashboard'], ['Watchlists', 'watchlists'], ...rest];

const LISTS = [
  ['Watch Next', elaine, 'Next downloaded episode for each tracked show.', '3 items', 'watch-next'],
  ['Upcoming', elaine, "Upcoming releases for shows and movies you're tracking.", '5 items', 'upcoming'],
  ['Cliffhangers', houdini, 'One chapter at a time.', '3 items', 'watchlist'],
  ['Early Westerns', train, 'From the Edison archive.', '1 item', 'watchlist'],
  ['Silent film night', circus, 'Comedies and adventures from the silent era.', '5 items', 'watchlist'],
];
const listCard = ([name, m, desc, count, href]) => `<li><a class="wl-card" href="${href}.html"><img class="thumb" src="${m.img}" alt="${esc(name)}'s Poster Image" width="52" height="78"><span class="two"><b>${name}</b><small>${desc}</small><small>${count}</small></span></a></li>`;

const NIGHT = [[circus, '1928'], [train, '1903'], [houdini, 'S01E03'], [elaine, 'S01E03 · The Vanishing Jewels'], [raider, 'S01E03']];
const item = ([m, sub], i, all) => `<li class="row-item"><a href="${m.page}.html">${thumb(m)}</a>${two(m.name, sub)}<div class="td-a">${rowBtn('Play', 'play', { href: 'player.html' })}${rowBtn('Move up', 'arrow-up', { off: i === 0, cls: 'mv' })}${rowBtn('Move down', 'arrow-down', { off: i === all.length - 1, cls: 'mv' })}${more()}</div></li>`;
const head = (m, title, desc, count, actions = []) => hero({ m, badges: [], title, text: desc, meta: count, actions });

const NEXT = [[elaine, 'S01E03 · The Vanishing Jewels', '8:50', '10:50', 45], [houdini, 'S01E03', '12:45', '5:05', 71], [raider, 'S01E03', '3:35', '15:05', 19]];
const next = ([m, sub, a, b, pct]) => `<li class="row-item"><a href="${m.page}.html">${thumb(m)}</a>${two(`<a href="${m.page}.html">${m.name}</a>`, sub)}<div class="meter">${progress(pct)}<p><span>${a}</span><span>${b}</span><span>${pct}%</span></p></div><div class="td-a">${btn('Resume', { v: 'ghost', icon: 'play', only: true, size: 'sm', href: 'player.html' })}${more()}</div></li>`;

const DATES = ['Mon, Dec 28, 1914', 'Mon, Jan 4, 1915', 'Mon, Jan 11, 1915', 'Mon, Jan 18, 1915', 'Mon, Jan 25, 1915'];
const soon = (d, i) => `<h2 class="row-h">${d}</h2><ul class="rows"><li class="row-item"><a href="show.html">${thumb(elaine)}</a>${two(elaine.name, `S01E0${i + 1}`)}</li></ul>`;

const menuSheet = () => `<div class="layer"><div class="scrim"></div>${shell({ nav: 'dashboard', crumbs: [['Dashboard']], body: '' }).match(/<aside class="side">[\s\S]*?<\/aside>/)[0].replace('class="side"', 'class="side side-sheet"')}</div>`;

export default {
  watchlists: () => ({ title: 'Watchlists', nav: 'watchlists', crumbs: [['Dashboard', 'dashboard'], ['Watchlists']], body: [toolbar('Search or filter watchlists…', { filters: [btn('Name A–Z', { v: 'outline', icon: 'arrow-up-down' })], primary: btn('Add Watchlist', { icon: 'plus' }) }), `<ul class="wl-grid">${LISTS.map(listCard).join('')}</ul>`] }),
  watchlist: () => ({ title: 'Silent film night', nav: 'watchlists', crumbs: crumbs(['Silent film night']), body: [head(circus, 'Silent film night', 'Comedies and adventures from the silent era.', '5 items', [btn('Settings', { v: 'outline', icon: 'settings', size: 'sm' }), btn('Delete', { v: 'danger', icon: 'trash-2', size: 'sm' })]), `<ul class="rows">${NIGHT.map(item).join('')}</ul>`] }),
  'watch-next': () => ({ title: 'Watch Next', nav: 'watchlists', crumbs: crumbs(['Watch Next']), body: [head(elaine, 'Watch Next', 'Next downloaded episode for each tracked show.', '3 items'), `<ul class="rows">${NEXT.map(next).join('')}</ul>`] }),
  upcoming: () => ({ title: 'Upcoming', nav: 'watchlists', crumbs: crumbs(['Upcoming']), body: [toolbar('Search or filter upcoming…', { filters: [btn('Sun, Dec 27, 1914 – Tue, Jan 26, 1915', { v: 'outline', icon: 'calendar-range' }), btn('Soonest first', { v: 'outline', icon: 'arrow-up-down' })] }), DATES.map(soon).join('')] }),
  more: () => ({ title: 'More', nav: 'more', crumbs: [['Dashboard']], body: dashBody(), over: menuSheet() }),
};
