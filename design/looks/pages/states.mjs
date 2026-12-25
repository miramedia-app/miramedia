// Loading, empty, error, no access and not found: media-grid-skeleton.tsx, data-list-skeleton.tsx, data-list-empty.tsx, (dashboard)/error.tsx, not-found.tsx.
import { btn, empty, section, toolbar } from '../parts.mjs';

const sort = [btn('Name A–Z', { v: 'outline', icon: 'arrow-up-down' }), btn('Views', { v: 'outline', icon: 'bookmark' })];
const addMovie = btn('Add Movie', { icon: 'plus', href: 'add-movie.html' });
const movieBar = (filters = sort, count = 0) => toolbar('Search or filter movies…', { filters, primary: addMovie, count });
const moviesPage = (body) => ({ title: 'Movies', nav: 'movies', crumbs: [['Dashboard', 'dashboard'], ['Movies']], body: [movieBar(), ...[body].flat()] });
const bone = (cls = '') => `<i class="skel ${cls}"></i>`;

const gridSkeleton = (count) => `<ul class="media-grid skel-grid" aria-busy="true" aria-label="Loading movies">${Array.from({ length: count }, () => `<li class="skel-card">${bone('skel-poster')}<div>${bone('skel-line')}${bone('skel-line')}${bone('skel-btn')}</div></li>`).join('')}</ul>`;
const rowSkeleton = (rows) => `<div class="skel-list" aria-busy="true" aria-label="Loading torrents">${Array.from({ length: rows }, () => `<div class="skel-row">${bone('skel-box')}${bone('skel-s')}${bone('skel-fill')}${bone('skel-m')}${bone('skel-l')}</div>`).join('')}</div>`;

const missing = (text, title, name, actions) => empty(text, { icon: name, title, action: actions });

export default {
  loading: () => moviesPage([gridSkeleton(5), section('Torrents', rowSkeleton(6))]),
  'empty-library': () => moviesPage(missing('Add a movie to start building your library.', 'No movies yet', 'film')),
  'no-results': () => ({ ...moviesPage(''), body: [movieBar([...sort, btn('Genre', { v: 'outline', icon: 'layers' })], 1), missing('No movies match your search or filters.', 'No matching movies', 'film')] }),
  'page-error': () => ({
    title: 'This page could not be shown', nav: 'dashboard', crumbs: [['Dashboard', 'dashboard'], ['Error']],
    body: [missing('Something went wrong while loading this page. Try again. If the problem continues, check System Logs.<span class="state-msg">Request failed with status 500</span>', 'This page could not be shown', 'triangle-alert', `<div class="line state-a">${btn('Try again', { v: 'outline', size: 'sm' })}${btn('Go to dashboard', { v: 'outline', size: 'sm', href: 'dashboard.html' })}</div>`)],
  }),
  'no-access': () => ({
    title: 'Encodes', nav: 'encodes', crumbs: [['Dashboard', 'dashboard'], ['Encodes']], admin: false,
    body: missing('Only an administrator can open this page. Ask an administrator if you need access.', 'Admin access required', 'shield-alert', btn('Go to dashboard', { v: 'outline', size: 'sm', href: 'dashboard.html' })),
  }),
  'not-found': () => ({
    title: 'Page not found', area: 'signin',
    body: `<main id="main" class="lost">${missing('This page does not exist. Check the address, or go back to the dashboard.', 'Page not found', 'compass', btn('Go to dashboard', { v: 'outline', size: 'sm', href: 'dashboard.html' }))}</main>`,
  }),
};
