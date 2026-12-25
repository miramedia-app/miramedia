// The design lab. The address holds the whole state, so a copied link opens the same view:
//   /lab/                                 overview   every design (?show=looks: a collection, a section or star; &q=)
//   /lab/?d=1-current                     board      every page of one design
//   /lab/?d=1-current&p=dashboard&w=390   viewer     one page at a real width (&mode=light, &v=1 for a saved version)
//   /lab/?c=1-current,2-marquee&w=390     compare    designs and versions side by side. Short forms: a section or collection
//                                                    (c=looks), the shortlist (c=star), every version (c=versions:1-current)
const collections = await (await fetch('/lab/registry.json')).json();
const items = collections.flatMap((c) => c.items);
const $ = (s, root = document) => root.querySelector(s);
const bar = $('#bar'), view = $('#view');

const ICON = {
  grid: '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"/>', left: '<path d="m15 6-6 6 6 6"/>', right: '<path d="m9 6 6 6-6 6"/>', star: '<path d="m12 3.6 2.6 5.3 5.8.8-4.2 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8L3.6 9.7l5.8-.8z"/>',
  more: '<path d="M5 12h.01M12 12h.01M19 12h.01" stroke-width="3"/>', down: '<path d="m6 9 6 6 6-6"/>', open: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>', link: '<path d="M10 13.5a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1.2 1.2M14 10.5a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.2-1.2"/>', compare: '<path d="M4 5h4v14H4zM10 5h4v14h-4zM16 5h4v14h-4z"/>', notes: '<path d="M4 5h16v14H4zM14 5v14"/>', close: '<path d="M6 6l12 12M18 6 6 18"/>', check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>', theme: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/>', search: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4.5-4.5"/>',
};
const icon = (n) => `<svg viewBox="0 0 24 24" aria-hidden="true">${ICON[n]}</svg>`;
const esc = (t = '') => String(t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ---------- State ---------- */
const read = () => Object.fromEntries(new URLSearchParams(location.search));
// Older links used k, set and star for the filter, and other ids for some designs (`was` in the registry).
const renamed = new Map([...collections.flatMap((c) => c.sections).map((s) => [s.was, s.key]), ...items.map((i) => [i.was, i.id])].flatMap(([was = [], now]) => was.map((old) => [old, now])));
const current = (text) => text.replace(/[\w-]+/g, (id) => renamed.get(id) ?? id);
const readState = () => { const { k, set, star, ...s } = read(); for (const key of ['d', 'c', 'show', 'at']) if (s[key]) s[key] = current(s[key]); const show = star ? 'star' : set || k; return show ? { show: current(show), ...s } : s; };
let state = readState();
const hrefOf = (s) => { const q = new URLSearchParams(Object.entries(s).filter(([, v]) => v)); return `/lab/${q.size ? `?${q}` : ''}`; };
const go = (next, { replace = false } = {}) => { history[replace ? 'replaceState' : 'pushState'](null, '', hrefOf(next)); state = readState(); draw(); };
const store = { get: (k, or) => { try { return JSON.parse(localStorage.getItem(`mm-lab-${k}`)) ?? or; } catch { return or; } }, set: (k, v) => { try { localStorage.setItem(`mm-lab-${k}`, JSON.stringify(v)); } catch { /* private window: the choice lasts until reload */ } } };
let stars = store.get('stars', []).map(current).filter((id) => items.some((i) => i.id === id));
let notesOpen = innerWidth > 1180 && store.get('notes', true); // On a narrow screen the notes cover the page, so they start closed.
const theme = (t) => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
theme(store.get('theme', ''));
const toast = (text) => { const el = $('#toast'); el.textContent = text; el.classList.add('show'); clearTimeout(toast.t); toast.t = setTimeout(() => el.classList.remove('show'), 1800); };
const copy = async (text, done) => { try { await navigator.clipboard.writeText(text); toast(done); } catch { toast('The browser did not allow the copy'); } };

const itemOf = (id) => items.find((i) => i.id === id);
const homeOf = (item) => collections.find((c) => c.key === item.collection);
const groupsOf = (item) => homeOf(item).groups.map((g) => ({ ...g, pages: g.pages.filter((p) => item.pages.includes(p.key)) })).filter((g) => g.pages.length);
const pagesOf = (item) => groupsOf(item).flatMap((g) => g.pages.map((p) => ({ ...p, group: g.key })));
/** The same page in another item, or its first page when it does not have that one. */
const pageIn = (item, key) => pagesOf(item).find((p) => p.key === key) ?? pagesOf(item)[0];
const versionOf = (item, n) => item.versions.find((v) => String(v.version) === String(n));
const srcOf = (item, p, { mode, v, touch } = {}) => { const q = new URLSearchParams({ ...(mode && { mode }), ...(touch && { touch: 1 }) }); return `${v ? `/archive/${item.collection}/${item.id}/v${v}/${p.key}.html` : item.urls[p.key]}${q.size ? `?${q}` : ''}`; };
const thumb = (item, kind) => `/lab/thumbs/${item.id}-${kind}.webp`;
const WIDTHS = [['1920', 'Large desktop'], ['1440', 'Desktop'], ['1280', 'Laptop'], ['1180', 'Tablet landscape'], ['820', 'Tablet'], ['844', 'Phone landscape'], ['390', 'Phone'], ['360', 'Small phone']];
const HEIGHT = { 1920: 1080, 1440: 900, 1280: 800, 1180: 820, 820: 1100, 844: 390, 390: 844, 360: 740 };
/** A tablet on its side is as wide as a small laptop, so the page must be told that it is a touch screen. */
const isTouch = (w) => String(w) === '1180';
const sizeOf = (p, w) => (Array.isArray(p.frame) ? p.frame : p.frame === 'phone' ? [390, 844] : [Number(w), HEIGHT[w] ?? 900]);
/** Pages have a light and a dark theme. Images with a fixed size have one. */
const hasModes = (p) => !Array.isArray(p.frame);
const STATUS = { built: 'Built', chosen: 'Chosen', open: 'Open', 'not-chosen': 'Not chosen', retired: 'Retired' };

/* ---------- Small parts ---------- */
const here = (on) => (on ? ' aria-current="page"' : '');
const tag = (d) => (d.status ? `<span class="tag" data-status="${d.status}">${/^(built|chosen)$/.test(d.status) ? icon('check') : ''}${STATUS[d.status] ?? esc(d.status)}</span>` : '');
/** The label on a card. It says nothing when every design of the collection has it. */
const cardTag = (d) => (/^(built|chosen)$/.test(d.status) && homeOf(d).items.some((i) => i.status !== d.status) ? tag(d) : '');
const star = (d) => `<button class="btn icon plain star" type="button" data-star="${d.id}" aria-pressed="${stars.includes(d.id)}" aria-label="Shortlist ${esc(d.name)}" title="Shortlist (S)">${icon('star')}</button>`;
const option = (value, label, on) => `<option value="${esc(value)}"${on ? ' selected' : ''}>${esc(label)}</option>`;
const select = (key, label, options) => `<select class="pick" data-pick="${key}" aria-label="${label}" title="${label}">${options}</select>`;

const sectionOf = (d) => homeOf(d).sections.find((s) => s.key === d.section);
/** A brand has the same name and number in each set, so its set goes with it where the set is not already visible. */
const setOf = (d) => (isBrand(d) ? sectionOf(d).title : '');
const fullName = (d) => `${d.name}${isBrand(d) ? `, ${setOf(d)}` : ''}`;
const bySection = (list, fn) => collections.flatMap((c) => c.sections).map((s) => [s, list.filter((i) => i.section === s.key)]).filter(([, own]) => own.length).map(([s, own]) => fn(s, own)).join('');
const inShow = (d, key) => !key || (key === 'star' ? stars.includes(d.id) : [d.collection, d.section].includes(key));
/** The same brand in each set, or every design of the set. */
const familyOf = (d) => items.filter((i) => (d.peer ? i.peer?.key === d.peer.key : i.section === d.section));
const isBrand = (d) => homeOf(d).sets;

const widthPick = (w) => select('w', 'Width', WIDTHS.map(([v, l]) => option(v, l, v === w)).join(''));
const pagePick = (groups, value, all = false) => select('p', 'Page', `${all ? option('', 'All pages', !value) : ''}${groups.map((g) => `<optgroup label="${esc(g.label)}">${g.pages.map((p) => option(p.key, p.label, p.key === value)).join('')}</optgroup>`).join('')}`);

/** A button that opens a panel. The browser closes it on Escape and on a press outside, and gives the focus back. */
const popup = (id, label, content, { cls = '', name = '' } = {}) => `<button class="btn ${cls}" type="button" popovertarget="${id}"${name ? ` aria-label="${name}" title="${name}"` : ''}>${label}</button><div class="pop ${id}" id="${id}" popover>${content}</div>`;
const menuLink = (href, label, note = '') => `<a href="${href}">${esc(label)}${note ? `<small class="num">${esc(note)}</small>` : ''}</a>`;
const menuDo = (what, label) => `<button type="button" data-do="${what}">${label}</button>`;
const more = (...own) => popup('more', icon('more'), `${own.join('')}${menuDo('copy', 'Copy link')}${menuDo('theme', 'Switch light or dark')}`, { cls: 'icon plain', name: 'More' });

/** Everything you can put side by side, for one design or for the whole lab. */
const compareMenu = (d, p) => {
  const at = { p: p?.key, w: state.w || (innerWidth < 820 ? '390' : '1440') };
  const to = (c) => hrefOf({ c, at: d?.id, ...at });
  const sections = d ? [sectionOf(d)] : collections.flatMap((c) => c.sections);
  const sets = [...(d?.peer && isBrand(d) ? [menuLink(to(d.peer.key), `${d.name} in every set`, String(familyOf(d).length))] : []), ...sections.map((s) => menuLink(to(s.key), s.title, String(items.filter((i) => i.section === s.key).length))), ...(stars.length ? [menuLink(to('star'), 'Shortlist', String(stars.length))] : [])];
  const saved = sections.filter((s) => items.some((i) => i.section === s.key && i.versions.length));
  const versions = [...(d?.versions.length ? [menuLink(to(`versions:${d.id}`), fullName(d), String(d.versions.length))] : []), ...saved.map((s) => menuLink(to(`versions:${s.key}`), s.title))];
  return popup('compare', `${icon('compare')}Compare`, `<h3>Designs</h3>${sets.join('')}<h3>Versions</h3>${versions.join('') || '<p>None saved yet</p>'}`);
};

/** One picker for every design: pictures, search, the open design in view. Its content is made when it opens. */
const picker = (label) => popup('picker', `<span class="cut">${esc(label)}</span>${icon('down')}`, '', { cls: 'design', name: label === 'Add' ? 'Add to compare' : 'Change design' });
const pickerList = (q) => {
  const adding = Boolean(state.c), refs = adding ? refsOf(state.c) : [];
  const entry = (i, v, note) => `<a href="${adding ? hrefOf({ ...state, at: '', c: [...refs, v ? `${i.id}@${v}` : i.id].join(',') }) : swapHref(i)}" data-swap${here(i.id === state.d)}><img src="${thumb(i, homeOf(i).thumbs[0])}" alt="" loading="lazy"><span class="cut">${esc(i.name)}${v ? ` <small>${esc([setOf(i), `v${v}`].filter(Boolean).join(', '))}</small>` : ''}</span>${note ? `<small class="cut">${esc(note)}</small>` : ''}</a>`;
  const block = (title, list) => `<section><h3>${esc(title)}</h3><div class="grid">${list.join('')}</div></section>`;
  const found = items.filter((i) => hasWords(i, q) && !(adding && refs.includes(i.id)));
  const saved = adding ? [...new Set(refs.map((ref) => itemOf(ref.split('@')[0])))].flatMap((i) => i.versions.filter((v) => !refs.includes(`${i.id}@${v.version}`)).map((v) => entry(i, v.version, v.note))) : [];
  return `${saved.length && !q ? block('Saved versions', saved) : ''}${bySection(found, (s, own) => block(s.title, own.map((i) => entry(i))))}` || '<p>No design matches</p>';
};
/** The same page of another design. */
const swapHref = (i) => hrefOf({ ...state, v: '', d: i.id, p: state.p ? pageIn(i, state.p).key : i.pages.length === 1 ? i.pages[0] : '' });

/** A page drawn at its real size and scaled to fit. Frames load only when they come near the screen. */
const frame = (d, p, w, scaleTo, { lazy = false, live = false, tall = 0, ...which } = {}) => {
  const [fw, base] = sizeOf(p, w);
  const scale = Math.min(1, scaleTo / fw);
  const fh = p.frame === 'page' ? Math.max(base, Math.round(tall / scale)) : base;
  const src = srcOf(d, p, { ...which, touch: isTouch(w) && p.frame === 'page' });
  return `<div class="frame${fw === 390 ? ' is-phone' : ''}" style="width:${Math.round(fw * scale)}px;height:${Math.round(fh * scale)}px"><iframe title="${esc(d.name)}, ${esc(p.label)}" width="${fw}" height="${fh}" style="transform:scale(${scale})" ${lazy ? `data-src="${src}"${live ? '' : ' tabindex="-1"'}` : `src="${src}"`}></iframe></div>`;
};
const near = new IntersectionObserver((seen) => { for (const i of seen) if (i.isIntersecting) { i.target.src = i.target.dataset.src; near.unobserve(i.target); } }, { rootMargin: '600px' });
const watchFrames = () => view.querySelectorAll('iframe[data-src]').forEach((f) => near.observe(f));

/* ---------- Overview ---------- */
const plain = (t) => t.toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
const words = new Map(items.map((i) => [i.id, plain([i.id, i.name, i.summary, STATUS[i.status], i.peer?.label, sectionOf(i).title, homeOf(i).title, ...(isBrand(i) ? [] : pagesOf(i).map((x) => x.label)), ...(i.facts ?? []).flat()].filter(Boolean).join(' '))]));
const hasWords = (d, q) => plain(q ?? '').split(' ').every((w) => words.get(d.id).includes(w));
const card = (d) => `<li class="card"><a class="open" href="${hrefOf(d.pages.length === 1 ? { d: d.id, p: d.pages[0] } : { d: d.id })}" aria-label="Open ${esc(d.name)}"><span class="mosaic n${homeOf(d).thumbs.length}">${homeOf(d).thumbs.map((k) => `<img class="t-${k}" src="${thumb(d, k)}" alt="" loading="lazy">`).join('')}</span></a><footer><div><h3>${esc(d.name)}${cardTag(d)}</h3><p title="${esc(d.summary)}">${esc(d.summary)}</p></div>${star(d)}</footer></li>`;
const listNow = () => {
  const shown = items.filter((i) => inShow(i, state.show) && hasWords(i, state.q));
  if (shown.length) return bySection(shown, (s, own) => `<section class="set"><div class="set-head"><h2>${esc(s.title)} <small class="num">${own.length}</small></h2>${s.overview ? `<a class="btn" target="_blank" rel="noreferrer" href="${esc(s.overview)}">${icon('open')}Overview</a>` : ''}</div><ul class="cards">${own.map(card).join('')}</ul></section>`);
  return state.show === 'star' && !stars.length ? '<p class="empty"><b>Your shortlist is empty</b>Press the star on a design.</p>' : '<p class="empty"><b>No design matches</b>Change the search or the dropdown.</p>';
};
/** One dropdown for everything: each collection, and the sets inside it. */
const showPick = () => {
  const n = (key) => items.filter((i) => inShow(i, key)).length;
  const options = collections.map((c) => { const parts = c.sections.map((s) => [s.key, s.title]); return parts.length > 1 ? `<optgroup label="${esc(c.title)}">${[[c.key, `All ${c.title.toLowerCase()}`], ...parts].map(([k, l]) => option(k, `${l} (${n(k)})`, k === state.show)).join('')}</optgroup>` : option(c.key, `${c.title} (${c.items.length})`, c.key === state.show); });
  return select('show', 'Show', `${option('', `Everything (${items.length})`, !state.show)}${option('star', `Shortlist (${stars.length})`, state.show === 'star')}${options.join('')}`);
};
let lastList = {};
const overview = () => {
  lastList = state;
  bar.innerHTML = `<a class="home" href="/lab/">${icon('grid')}Design lab</a><div class="tools">${showPick()}<label class="field">${icon('search')}<input type="search" id="q" placeholder="Search" aria-label="Search designs" value="${esc(state.q)}"></label></div><div class="acts">${compareMenu()}${more()}</div>`;
  view.innerHTML = `<div class="over" id="list">${listNow()}</div>`;
};

/* ---------- One design ---------- */
const saveCommand = (d) => `node design/lab/version.mjs ${d.id} "What this version is"`;
const aside = (d) => `<aside class="aside" aria-label="Notes"><h2>${esc(d.name)}</h2>${isBrand(d) ? `<p>${esc(setOf(d))}</p>` : ''}${tag(d)}<p class="idea">${esc(d.summary)}</p><dl>${(d.facts ?? []).map(([t, text]) => `<dt>${esc(t)}</dt><dd>${esc(text)}</dd>`).join('')}</dl>${d.docs?.length ? `<h3>Documents</h3><ul class="docs">${d.docs.map(([label, url]) => `<li><a target="_blank" rel="noreferrer" href="${esc(url)}">${icon('open')}${esc(label)}</a></li>`).join('')}</ul>` : ''}${d.versions.length ? `<h3>Versions</h3><dl>${d.versions.map((v) => `<dt>v${v.version} <small class="num">${v.date}</small></dt><dd>${esc(v.note)}</dd>`).join('')}</dl>` : ''}</aside>`;
const designBar = (d, p) => {
  const w = state.w || (innerWidth < 820 ? '390' : '1440');
  const step = (by, name, glyph) => `<button class="btn icon" type="button" data-step="${by}" aria-label="${name}" title="${name} (${by < 0 ? '←' : '→'})">${icon(glyph)}</button>`;
  const set = isBrand(d) ? select('d', 'Set', familyOf(d).map((i) => option(i.id, sectionOf(i).title, i.id === d.id)).join('')) : '';
  const version = d.versions.length ? select('v', 'Version', `${option('', 'Latest', !state.v)}${d.versions.map((v) => option(v.version, `v${v.version}: ${v.note}`, String(v.version) === state.v)).join('')}`) : '';
  bar.innerHTML = `<a class="home" href="${hrefOf(lastList)}" aria-label="All designs" title="All designs">${icon('grid')}</a><div class="group">${step(-1, 'Previous design', 'left')}${picker(d.name)}${step(1, 'Next design', 'right')}</div><div class="tools">${set}${d.pages.length > 1 ? pagePick(groupsOf(d), p?.key, true) : ''}${p?.frame === 'page' ? widthPick(w) : ''}${p && hasModes(p) ? select('mode', 'Theme', option('', `${d.mode === 'light' ? 'Light' : 'Dark'} theme`, !state.mode || state.mode === d.mode) + (d.mode === 'light' ? option('dark', 'Dark theme', state.mode === 'dark') : option('light', 'Light theme', state.mode === 'light'))) : ''}${version}</div><div class="acts">${compareMenu(d, p)}${star(d)}${more(menuDo('star', stars.includes(d.id) ? 'Remove from shortlist' : 'Add to shortlist'), menuDo('notes', notesOpen ? 'Hide notes' : 'Show notes'), p ? `<a target="_blank" rel="noreferrer" id="full" href="${srcOf(d, p, { dark: state.mode === 'dark' && p.group === 'mail', v: state.v })}">Open the page alone</a>` : '', menuDo('save', 'Copy the command that saves a version'))}</div>`;
  return w;
};

// The board shows the pages of each group at the sizes people use them.
const tile = (d, p, w, size, small = '') => `<figure class="tile"><a href="${hrefOf({ d: d.id, p: p.key, w, v: state.v })}" aria-label="Open ${esc(p.label)}">${frame(d, p, w, sizeOf(p, w)[0] > sizeOf(p, w)[1] || w !== '390' ? Math.min(size, innerWidth - 40) : Math.min(size, 220), { lazy: true, v: state.v })}</a><figcaption>${esc(p.label)}${small ? `<small>${small}</small>` : ''}${d.chosen?.includes(p.key) ? `<span class="tag" data-status="built">${icon('check')}Chosen</span>` : ''}</figcaption></figure>`;
const board = (d) => {
  designBar(d);
  const section = (g) => {
    const all = g.pages.flatMap((p) => (p.board ?? g.board).map(([w, size]) => ({ p, w, size }))).sort((a, b) => b.w - a.w);
    const mixed = new Set(all.map((t) => t.w)).size > 1;
    return `<section><h2>${esc(g.label)}</h2><div class="tiles">${all.map((t) => tile(d, t.p, t.w, t.size, mixed ? (WIDTHS.find(([v]) => v === t.w)?.[1] ?? t.w).toLowerCase() : '')).join('')}</div></section>`;
  };
  view.innerHTML = `<div class="work${notesOpen ? ' notes' : ''}"><div class="board">${groupsOf(d).map(section).join('')}</div>${notesOpen ? aside(d) : ''}</div>`;
  watchFrames();
};

const viewer = (d, p, scrolled) => {
  const w = designBar(d, p);
  const which = { mode: hasModes(p) ? state.mode : '', v: state.v };
  view.innerHTML = `<div class="work${notesOpen ? ' notes' : ''}"><div class="shelf" id="shelf"></div>${notesOpen ? aside(d) : ''}</div>`;
  const shelf = $('#shelf');
  const [fw, fh] = sizeOf(p, w);
  const phone = fw === 390, small = innerWidth <= 820;
  const room = shelf.clientWidth - (small ? (phone ? 0 : 28) : 48);
  const high = Math.max((small ? innerHeight - bar.offsetHeight : shelf.clientHeight) - (phone ? (small ? 0 : 64) : small ? 28 : 48), 480);
  // A fixed image fits whole. A page fills the width, and its frame is as tall as the space so it scrolls like a browser.
  const scale = Math.min(1, room / fw, Array.isArray(p.frame) ? high / fh : 1);
  const height = Array.isArray(p.frame) ? fh : phone ? Math.min(Math.max(high / scale, 700), 844) : Math.max(high / scale, 600);
  shelf.innerHTML = frame(d, p, w, fw * scale, which);
  const page = $('iframe', shelf);
  $('.frame', shelf).style.height = `${Math.round(height * scale)}px`; page.height = height;
  // Another set, starter or version of the same page opens at the place you were looking at.
  if (scrolled) page.addEventListener('load', () => page.contentWindow.scrollTo({ top: scrolled, behavior: 'instant' }), { once: true });
};

/* ---------- Compare ---------- */
/** What c means, as a list of "<id>" and "<id>@<version>". */
const refsOf = (c) => {
  if (c === 'star') return stars;
  const inScope = (key) => items.filter((i) => inShow(i, key));
  const withVersions = (d) => [d.id, ...d.versions.map((v) => `${d.id}@${v.version}`)];
  if (c.startsWith('versions:')) { const key = c.slice(9), d = itemOf(key); return d ? withVersions(d) : inScope(key).filter((i) => i.versions.length).flatMap(withVersions); }
  const peers = items.filter((i) => i.peer?.key === c);
  const family = (peers.length ? peers : inScope(c)).map((i) => i.id);
  return family.length ? family : [...new Set(c.split(','))].filter((ref) => { const [id, v] = ref.split('@'); const d = itemOf(id); return d && (!v || versionOf(d, v)); });
};
/** Versions of one design scroll together, so a change is easy to see. */
const scrollTogether = (row) => {
  const frames = [...row.querySelectorAll('iframe')];
  let leader = null;
  for (const f of frames) f.addEventListener('load', () => f.contentWindow.addEventListener('scroll', () => {
    if (leader && leader !== f) return;
    leader = f; clearTimeout(row.t); row.t = setTimeout(() => { leader = null; }, 120);
    for (const other of frames) if (other !== f) other.contentWindow?.scrollTo({ top: f.contentWindow.scrollY, behavior: 'instant' });
  }, { passive: true }));
};
const stepBtn = (by, name, glyph) => `<button class="btn icon" type="button" data-step="${by}" aria-label="${name}" title="${name} (${by < 0 ? '←' : '→'})">${icon(glyph)}</button>`;
const compareTitle = (c) => { const peer = items.find((i) => i.peer?.key === c); if (peer) return `${peer.name} in every set`; const home = collections.find((h) => h.sections.some((x) => x.key === c)); if (home) return `${home.title}, ${home.sections.find((x) => x.key === c).title.toLowerCase()}`; const d = itemOf(c.replace('versions:', '')); return d ? `${d.name}, versions` : 'Compare'; };
const compare = () => {
  const refs = refsOf(state.c);
  const shown = refs.map((ref) => { const [id, v] = ref.split('@'); const d = itemOf(id); return { ref, d, v, note: v ? versionOf(d, v).note : '' }; });
  const homes = [...new Set(shown.map((t) => homeOf(t.d)))];
  const groups = homes.length === 1 ? homes[0].groups.map((g) => ({ ...g, pages: g.pages.filter((p) => shown.some((t) => t.d.pages.includes(p.key))) })).filter((g) => g.pages.length) : [];
  const p = shown.length ? pageIn(shown[0].d, state.p) : null;
  const w = state.w || '390';
  const picked = shown.map((t) => t.d);
  bar.innerHTML = `<a class="home" href="${hrefOf(lastList)}" aria-label="All designs" title="All designs">${icon('grid')}</a>${compareSteps(state.c).length > 1 ? `<div class="group">${stepBtn(-1, 'Previous comparison', 'left')}<span class="btn now" title="${esc(compareTitle(state.c))}"><span class="cut">${esc(compareTitle(state.c))}</span> <small class="num">${shown.length}</small></span>${stepBtn(1, 'Next comparison', 'right')}</div>` : `<h1>Compare <small class="num">${shown.length}</small></h1>`}<div class="tools">${picker('Add')}${groups.flatMap((g) => g.pages).length > 1 ? pagePick(groups, p.key) : ''}${!p || p.frame === 'page' ? widthPick(w) : ''}</div><div class="acts">${more()}</div>`;
  // Versions of a whole set: one row for each design.
  const rows = state.c.startsWith('versions:') ? [...new Set(picked)].map((d) => shown.filter((t) => t.d === d)) : [shown];
  const most = Math.max(...rows.map((row) => row.length));
  const sizeFor = (q) => { const [fw] = sizeOf(q, w); return Math.min(fw <= 400 ? 360 : Math.max(420, Math.floor((innerWidth - 80) / Math.min(most, 3))), innerWidth - (innerWidth <= 820 ? 70 : 40)); };
  const tileLive = ({ ref, d, v, note }) => { const q = pageIn(d, state.p); const version = v ? `v${v}` : picked.filter((x) => x === d).length > 1 ? 'latest' : ''; const label = [setOf(d), version, q.key === p.key ? '' : q.label].filter(Boolean).join(', '); return `<figure class="tile" data-ref="${esc(ref)}"><figcaption><a href="${hrefOf({ d: d.id, p: q.key, w, v })}">${esc(d.name)}${label ? ` <small>${esc(label)}</small>` : ''}</a>${note ? `<small class="cut" title="${esc(note)}">${esc(note)}</small>` : ''}${d.chosen?.includes(q.key) ? `<span class="tag" data-status="built">${icon('check')}Chosen</span>` : ''}<span class="grow"></span>${v ? '' : star(d)}<button class="btn icon plain" type="button" data-remove="${esc(ref)}" aria-label="Remove ${esc(fullName(d))} ${version}" title="Remove">${icon('close')}</button></figcaption>${frame(d, q, w, sizeFor(q), { lazy: true, live: true, tall: innerHeight - 160, v })}</figure>`; };
  view.innerHTML = `<div class="compare">${shown.length ? rows.map((row) => `<div class="tiles">${row.map(tileLive).join('')}</div>`).join('') : '<p class="empty"><b>Nothing to compare</b>Use Add to choose a design.</p>'}</div>`;
  if (shown.length && rows.every((row) => row.every((t) => t.d === row[0].d))) view.querySelectorAll('.tiles').forEach(scrollTogether);
  watchFrames();
  // Coming from one design in a long list: start at that design.
  if (state.at && refs.indexOf(state.at) > 0) $(`[data-ref="${CSS.escape(state.at)}"]`)?.scrollIntoView({ block: 'center', inline: 'center' });
};

/* ---------- Draw and events ---------- */
// An iPhone zooms in when a small dropdown opens. This stops it; zoom with two fingers still works there.
if (/iPhone|iPad/.test(navigator.userAgent)) $('meta[name="viewport"]').content += ', maximum-scale=1';
let drawn = {}, byKeyboard = false;
const focusKey = (el) => ['data-pick', 'data-step', 'popovertarget'].filter((a) => el?.hasAttribute?.(a)).map((a) => `[${a}="${el.getAttribute(a)}"]`)[0];
function draw() {
  near.disconnect();
  const keep = byKeyboard && focusKey(document.activeElement);
  const d = itemOf(state.d);
  if (d && state.v && !versionOf(d, state.v)) state.v = '';
  const p = d && pagesOf(d).find((x) => x.key === state.p);
  const same = p && drawn.p === state.p && drawn.w === state.w && drawn.d;
  const scrolled = same ? $('#shelf iframe')?.contentWindow?.scrollY : 0;
  document.title = `${d ? `${fullName(d)}${p ? `, ${p.label}` : ''} · ` : state.c ? 'Compare · ' : ''}MiraMedia design lab`;
  document.body.classList.toggle('one', Boolean(d && !state.c));
  if (state.c) compare(); else if (p) viewer(d, p, scrolled); else if (d) board(d); else overview();
  drawn = { ...state };
  if (keep) $(keep)?.focus();
}
/** Another design, on the same page when it has it. */
const moveTo = (d) => go(Object.fromEntries(new URL(swapHref(d), location).searchParams), { replace: true });
/** The comparisons next to this one: the next brand in every set, the next set, or the versions of the next design. */
const compareSteps = (c) => {
  if (items.some((i) => i.peer?.key === c)) return [...new Set(items.filter((i) => i.peer).sort((a, b) => parseInt(a.name) - parseInt(b.name)).map((i) => i.peer.key))];
  const home = collections.find((h) => h.sections.some((x) => x.key === c));
  if (home) return home.sections.map((x) => x.key);
  const d = c.startsWith('versions:') && itemOf(c.slice(9));
  return d ? items.filter((i) => i.section === d.section && i.versions.length).map((i) => `versions:${i.id}`) : [];
};
const stepCompare = (by) => { const all = compareSteps(state.c), i = all.indexOf(state.c); if (i >= 0 && all.length > 1) go({ ...state, at: '', c: all[(i + by + all.length) % all.length] }, { replace: true }); };
const step = (by) => { if (state.c) return stepCompare(by); const d = itemOf(state.d); if (!d) return; const all = homeOf(d).sections.flatMap((s) => items.filter((i) => i.collection === d.collection && i.section === s.key)); moveTo(all[(all.indexOf(d) + by + all.length) % all.length]); };
const stepPage = (by) => { const d = itemOf(state.d); if (!d) return; const all = pagesOf(d); const i = all.findIndex((p) => p.key === state.p); go({ ...state, p: all[(i + by + all.length) % all.length].key }, { replace: true }); };
const toggleStar = (id) => { const on = !stars.includes(id); stars = on ? [...stars, id] : stars.filter((s) => s !== id); store.set('stars', stars); toast(`${fullName(itemOf(id))} ${on ? 'is in' : 'left'} your shortlist`); if (!state.d && !state.c) { const y = scrollY; overview(); scrollTo(0, y); } else if (state.c === 'star') draw(); else document.querySelectorAll(`[data-star="${id}"]`).forEach((b) => b.setAttribute('aria-pressed', on)); };
const DO = {
  theme: () => { const now = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); const next = now === 'dark' ? 'light' : 'dark'; theme(next); store.set('theme', next); },
  notes: () => { notesOpen = !notesOpen; store.set('notes', notesOpen); draw(); },
  star: () => { toggleStar(state.d); draw(); },
  copy: () => copy(location.href, 'Link copied'),
  save: () => copy(saveCommand(itemOf(state.d)), 'Command copied. Run it in the repo.'),
};
const typing = (e) => e.target.closest?.('input, select, textarea');
document.addEventListener('pointerdown', () => { byKeyboard = false; }, true);
document.addEventListener('keydown', () => { byKeyboard = true; }, true);
document.addEventListener('click', (e) => {
  const el = e.target.closest('[data-star], [data-remove], [data-do], [data-step], a[href^="/lab/"]');
  if (!el) return;
  if (el.dataset.star) return toggleStar(el.dataset.star);
  if (el.dataset.remove) return go({ ...state, at: '', c: refsOf(state.c).filter((r) => r !== el.dataset.remove).join(',') || 'none' }, { replace: true });
  if (el.dataset.do) { el.closest('[popover]')?.hidePopover(); return DO[el.dataset.do](); }
  if (el.dataset.step) return step(Number(el.dataset.step));
  if (el.target || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  e.preventDefault();
  go(Object.fromEntries(new URL(el.href).searchParams), { replace: 'swap' in el.dataset });
  if (!state.at && !('swap' in el.dataset)) scrollTo(0, 0);
});
document.addEventListener('change', (e) => {
  const key = e.target.dataset.pick, value = e.target.value;
  if (key === 'd') moveTo(itemOf(value));
  else if (key) { go({ ...state, at: '', [key]: value }, { replace: !['show', 'p'].includes(key) }); if (key === 'show') scrollTo(0, 0); }
});
document.addEventListener('input', (e) => {
  if (e.target.id === 'q') { state.q = e.target.value; lastList = state; history.replaceState(null, '', hrefOf(state)); $('#list').innerHTML = listNow(); scrollTo(0, 0); }
  if (e.target.id === 'find') $('#found').innerHTML = pickerList(e.target.value);
});
// Panels: under their button, inside the screen, and not visible before they are in place. On a touch screen the
// search does not take the focus, because the keyboard would cover the pictures. The picker starts at the open design.
document.addEventListener('beforetoggle', (e) => {
  if (e.newState !== 'open') return;
  e.target.style.opacity = 0;
  if (e.target.id === 'picker') e.target.innerHTML = `<label class="field">${icon('search')}<input type="search" id="find" placeholder="Search" aria-label="Search designs"${matchMedia('(pointer: coarse)').matches ? '' : ' autofocus'}></label><div id="found">${pickerList('')}</div>`;
}, true);
document.addEventListener('toggle', (e) => {
  if (e.newState !== 'open') return;
  const pop = e.target, box = $(`[popovertarget="${pop.id}"]`).getBoundingClientRect();
  pop.style.left = `${Math.max(8, Math.min(box.left, innerWidth - pop.offsetWidth - 8))}px`;
  pop.style.top = `${box.bottom + 6}px`;
  pop.style.maxHeight = `${innerHeight - box.bottom - 14}px`;
  pop.style.opacity = 1;
  const on = $('[aria-current]', pop), found = $('#found', pop);
  if (on) found.scrollTop = on.offsetTop - (found.clientHeight - on.offsetHeight) / 2;
}, true);
const onKey = (key) => { if (state.c && /Arrow(Up|Down)/.test(key)) return false; if (key === 'ArrowRight') step(1); else if (key === 'ArrowLeft') step(-1); else if (key === 'ArrowDown') stepPage(1); else if (key === 'ArrowUp') stepPage(-1); else return false; return true; };
/** In an open panel the arrows move between its choices, and Enter in the search opens the first one. */
const inPanel = (e, pop) => {
  const all = [...pop.querySelectorAll('a, button')].filter((x) => x.offsetParent), at = all.indexOf(document.activeElement);
  if (e.key === 'Enter' && e.target.id === 'find') { e.preventDefault(); return all[0]?.click(); }
  const grid = pop.id === 'picker' && at >= 0 ? getComputedStyle(all[at].parentElement).gridTemplateColumns.split(' ').length : 1;
  const by = { ArrowDown: grid, ArrowUp: -grid, ...(e.target.id === 'find' ? {} : { ArrowRight: 1, ArrowLeft: -1 }) }[e.key];
  if (!by) return;
  e.preventDefault();
  if (at + by < 0 && $('#find', pop)) return $('#find').focus();
  all[Math.max(0, Math.min(all.length - 1, at < 0 ? 0 : at + by))]?.focus();
};
addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const pop = $('[popover]:popover-open');
  if (pop) return inPanel(e, pop);
  if (typing(e)) return;
  if (e.key === 's' && itemOf(state.d)) return toggleStar(state.d);
  if (e.key === '/') { e.preventDefault(); return $('#q') ? $('#q').focus() : $('#picker')?.showPopover(); }
  // Up and down change the page only in the viewer, where the tool itself does not scroll.
  if (/Arrow(Up|Down)/.test(e.key) && !state.p) return;
  if ((state.d || state.c) && onKey(e.key)) e.preventDefault();
});
// A link followed inside the page moves the lab with it.
addEventListener('message', (e) => {
  if (e.origin !== location.origin || !e.data?.lab) return;
  if (e.data.lab === 'key') return /Left|Right/.test(e.data.key) && state.p ? onKey(e.data.key) : undefined;
  const d = itemOf(state.d);
  if (!d || !state.p || e.source !== $('#shelf iframe')?.contentWindow) return;
  const p = pagesOf(d).find((x) => srcOf(d, x, { v: state.v }) === e.data.path);
  if (p && p.key !== state.p) { state = { ...state, p: p.key }; history.replaceState(null, '', hrefOf(state)); draw(); }
});
addEventListener('popstate', () => { state = readState(); draw(); });
let width = innerWidth;
addEventListener('resize', () => { clearTimeout(draw.t); draw.t = setTimeout(() => { if (innerWidth !== width) { width = innerWidth; $('[popover]:popover-open')?.hidePopover(); if (state.d || state.c) draw(); } }, 200); });
draw();
