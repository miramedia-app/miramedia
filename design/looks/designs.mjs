// The looks and the pages. Every look draws every page.
export const LOOKS = [
  { id: '1-current', name: 'Current', mode: 'dark', section: 'current', status: 'built' },
  { id: '2-marquee', name: 'Marquee', mode: 'dark', section: 'future', status: 'open' },
  { id: '3-booth', name: 'Booth', mode: 'dark', section: 'future', status: 'open' },
  { id: '4-matinee', name: 'Matinee', mode: 'light', section: 'future', status: 'open' },
];

// frame: 'page' = any width, 'phone' = only made for 390, or a fixed [width, height]. FUT-… is the item in specs/roadmap.md.
export const GROUPS = [
  { key: 'app', label: 'Library and watching', pages: [
    ['dashboard', 'Dashboard'], ['dashboard-member', 'Dashboard, normal user'], ['shows', 'Shows'], ['show', 'A show'], ['add-show', 'Add a show'],
    ['movies', 'Movies'], ['library-filters', 'Library filters open'], ['movie', 'A movie'], ['add-movie', 'Add a movie'],
    ['watchlists', 'Watchlists'], ['watchlist', 'A watchlist'], ['watch-next', 'Watch Next'], ['upcoming', 'Upcoming'], ['more', 'More menu', 'phone'],
  ] },
  { key: 'panels', label: 'Dialogs and panels', pages: [
    ['request-movie', 'Request a movie'], ['movie-settings', 'Movie settings'], ['show-settings', 'Show settings'], ['player', 'Player'], ['search', 'Search releases'], ['diagnose', 'Diagnose a search'], ['subtitle-search', 'Search subtitles'],
    ['add-to-watchlist', 'Add to a watchlist'], ['delete-media', 'Delete a title'], ['account-menu', 'Account menu'],
  ] },
  { key: 'activity', label: 'Activity', pages: [
    ['requests', 'Requests'], ['torrents', 'Torrents'], ['torrents-selected', 'Torrents, some selected'], ['add-torrent', 'Add a torrent'], ['imports', 'Imports'], ['choose-destination', 'Choose a destination'], ['manual-map', 'Map files by hand'], ['encodes', 'Encodes'], ['notifications', 'Notifications'],
  ] },
  { key: 'system', label: 'Account, users and logs', pages: [
    ['account', 'My account'], ['api-token', 'Create an API token'], ['users', 'Users'], ['edit-user', 'Edit a user'], ['invite-user', 'Invite a user'], ['indexers', 'Indexers'], ['mirrors', 'Mirrors of an indexer'], ['logs', 'Logs'], ['log-entry', 'A log entry'],
  ] },
  { key: 'status', label: 'Status', pages: [
    ['storage', 'Storage'], ['database', 'Database'], ['tasks', 'Scheduled tasks'], ['notification-delivery', 'Notifications'], ['encode-status', 'Encodes'], ['blocked-releases', 'Blocked releases'], ['ignored-imports', 'Ignored imports'],
  ] },
  { key: 'settings', label: 'Settings', pages: [
    ['set-general', 'General'], ['set-updates', 'Updates'], ['set-metadata', 'Metadata'], ['set-torrents', 'Torrents'], ['set-indexers', 'Indexers'], ['set-scores', 'Scores'], ['set-subtitles', 'Subtitles'], ['set-imports', 'Imports'], ['set-libraries', 'Libraries'],
    ['set-playback', 'Playback'], ['set-encodes', 'Encodes'], ['set-watchlists', 'Watchlists'], ['set-requests', 'Requests'], ['set-notifications', 'Notifications'], ['set-authentication', 'Authentication'], ['set-reset', 'Reset all settings'], ['set-import', 'Import settings'],
  ] },
  { key: 'signin', label: 'Sign in', pages: [
    ['first-visit', 'First visit, create the administrator'], ['login', 'Login'], ['login-error', 'Login, wrong password'], ['signup', 'Sign up'], ['activation', 'Waiting for approval'], ['forgot', 'Forgot password'], ['forgot-sent', 'Reset email sent'], ['reset', 'Reset password'],
  ] },
  { key: 'states', label: 'States', pages: [
    ['loading', 'Loading'], ['empty-library', 'Empty library'], ['no-results', 'No results'], ['page-error', 'A page failed'], ['no-access', 'Admin access required'], ['not-found', 'Page not found'],
  ] },
  { key: 'planned', label: 'Planned pages', pages: [
    ['discover', 'Discover (FUT-FE-01)'], ['collections', 'Smart collections (FUT-FE-02)'], ['collection-rules', 'Collection rules (FUT-FE-02)'], ['saved-views', 'Saved list views (FUT-FE-04)'], ['calendar-link', 'Calendar subscription (FUT-FE-12)'],
    ['upgrades', 'Quality upgrades (FUT-FE-10)'], ['release-feeds', 'Release feeds (FUT-FE-09)'], ['mirror-health', 'Mirror health (FUT-FE-08)'], ['flagged-release', 'Flagged release (FUT-FE-11)'], ['usenet', 'Usenet downloads (FUT-FE-18)'],
    ['my-notifications', 'Notifications for each user (FUT-FE-13)'], ['webhook', 'Webhook (FUT-FE-14)'], ['sync-review', 'Viewing sync review (FUT-FE-15)'], ['storage-repair', 'Storage repairs (FUT-FE-17)'], ['recovery', 'Backup and recovery (FUT-ARCH-01)'],
    ['sessions', 'Second factor and sessions (FUT-SEC-13)'], ['user-access', 'Library access per user (FUT-SEC-12)'],
  ] },
  { key: 'mail', label: 'Emails', pages: [
    ['mail-reset', 'Password reset'], ['mail-approval', 'Account waiting for approval'], ['mail-invite', 'Invitation'], ['mail-ready', 'Ready to watch'], ['mail-request', 'Request approved'], ['mail-failed', 'Import needs attention'], ['mail-update', 'New version'], ['mail-digest', 'Weekly summary'], ['mail-test', 'Test message'],
  ] },
  { key: 'social', label: 'Social', pages: [
    ['og', 'Link image', [1200, 630]], ['github', 'GitHub social preview', [1280, 640]], ['readme', 'README header', [1280, 400]], ['post', 'Square post', [1080, 1080]], ['portrait', 'Portrait post', [1080, 1350]], ['story', 'Story', [1080, 1920]], ['release', 'Release card', [1200, 675]], ['cover-x', 'X cover', [1500, 500]], ['cover-linkedin', 'LinkedIn cover', [1584, 396]], ['avatar', 'Profile picture', [800, 800]],
  ] },
  { key: 'website', label: 'Website and docs', pages: [
    ['home', 'Project home page'], ['docs-home', 'Docs, start'], ['docs-guide', 'Docs, a guide'], ['docs-search', 'Docs, search'], ['api-reference', 'API reference'],
  ] },
  { key: 'brand', label: 'Brand', pages: [
    ['logo', 'Logo'], ['icons', 'App icons and favicon'], ['colours', 'Colours and type'], ['components', 'Components'],
  ] },
].map((g) => ({ ...g, pages: g.pages.map(([key, label, frame = 'page']) => ({ key, label, frame, group: g.key })) }));

export const PAGES = GROUPS.flatMap((g) => g.pages);
