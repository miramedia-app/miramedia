# Frontend

This spec describes the web app in `web/`: what it does now and where it goes next.

| Property | Value |
|---|---|
| Owner | `web/` |
| ID prefix | FE |
| Baseline | Version 1.2.0, `main` at `0933aa11` plus uncommitted working-tree changes |
| Framework | Next.js 16 static export, React 19, Tailwind CSS 4, shadcn/ui on Base UI |
| Routes | 33 |
| Related specs | [Architecture](architecture.md), [API](api.md), [Security](security.md), [Configuration](configuration.md), [Quality and release](quality-and-release.md) |

## Purpose and scope

The frontend is a single-page app. A browser loads static files from the MiraMedia backend and calls the JSON API. The same build also contains the documentation site.

This spec owns the page structure, the client data layer, the shared components, the design system, the docs site, and the frontend tests. Each domain spec owns the product rules behind its pages. The backend enforces every permission. The frontend only hides controls that a user cannot use.

## Stack

The versions come from `web/package.json`. A caret means that a compatible newer version can be installed.

| Area | Package and version |
|---|---|
| Runtime | Node.js 22.12 or later, pnpm 12.29.0 |
| Framework | next 16.5.2, react and react-dom 19.3.1 |
| Language | typescript ^7.0.2 |
| Styles | tailwindcss ^4.3.5, tailwind-merge ^3.7.3, class-variance-authority, clsx |
| UI primitives | @base-ui/react ^1.9.0, shadcn ^4.24.1 (style `base-nova`), lucide-react ^1.93.0 |
| Server state | @tanstack/react-query ^5.108.7 |
| Virtual lists | @tanstack/react-virtual ^3.15.2 |
| Theme and toasts | next-themes ^0.4.6, sonner ^2.0.8 |
| Fonts | geist ^1.10.0 |
| Video fallback | mediabunny ^1.66.8 with @mediabunny/ac3 |
| Docs | fumadocs-core and fumadocs-ui 17.0.1, fumadocs-mdx 16.1.4, @scalar/api-reference-react ^0.9.106 |
| Metrics | web-vitals ^6.2.3 |
| API client generator | orval ^8.53.0 |
| Unit tests | vitest ^5.1.2, jsdom ^31.3.0, @testing-library/react ^16.3.3 |
| Browser tests | @playwright/test ^1.66.0 |
| Lint and format | oxlint ^1.98.0, oxfmt ^0.83.0 |

| ID | Requirement |
|---|---|
| REQ-FE-001 | A developer must read the relevant guide in `web/node_modules/next/dist/docs/` before writing Next.js code, because the installed version differs from older versions. |
| REQ-FE-002 | A developer must follow the deprecation notices and the upgrade reminders that the installed Next.js CLI prints, unless the operator declines the upgrade. |
| REQ-FE-003 | The Next.js agent blocks in `web/AGENTS.md` must stay in the file, because `next dev` writes them again. |
| REQ-FE-004 | TypeScript must run in strict mode. An import from another folder must use the `@/` alias for `web/src/`. Files of the same feature can import each other with a relative path. |
| REQ-FE-005 | Code in `web/` must use a 2-space indent. |
| REQ-FE-006 | oxlint and oxfmt must be the only lint and format tools. `web/.oxlintrc.json` makes `no-explicit-any` and `react/rules-of-hooks` errors. |
| REQ-FE-007 | oxfmt must not format Markdown, MDX, the OpenAPI file, or the generated client. `web/.oxfmtrc.json` holds these exclusions. |

## Static export and serving

### Build

`web/next.config.ts` sets the build. A production build writes static files to `web/out/`. No Node.js server runs in production.

| ID | Requirement |
|---|---|
| REQ-FE-010 | A production build must use the `export` output mode with trailing slashes. |
| REQ-FE-011 | Images must use the unoptimized mode of `next/image`, because a static export has no image server. |
| REQ-FE-012 | The build must read the URL prefix from `BASE_PATH` and expose it as `NEXT_PUBLIC_BASE_PATH`. |
| REQ-FE-013 | The build must read the API origin from `NEXT_PUBLIC_API_URL`, and use `PUBLIC_API_URL` when the first name is not set. |
| REQ-FE-014 | The build must take the app version from `web/package.json` and expose it as `NEXT_PUBLIC_VERSION`. |
| REQ-FE-015 | The app must not depend on request-time server features. |

A static export does not support these Next.js features:

- request cookies, headers, and Draft Mode
- server actions, and route handlers that read the request
- a proxy, rewrites, redirects, and custom headers
- incremental static regeneration and the default image optimizer
- intercepting routes, and dynamic routes without build-time parameters

The rewrites in `web/next.config.ts` run only in development. They send `/api/` and the OpenAPI file to the backend, and they map detail pages to the exported shell. The development proxy timeout is 60,000 ms. Compression is off, because gzip in the development server would buffer live event streams.

### Dynamic routes

The IDs of shows, seasons, movies, and watchlists do not exist at build time. The build writes one shell page per dynamic route, with the placeholder `_shell` as the ID.

| ID | Requirement |
|---|---|
| REQ-FE-020 | Each page with a dynamic ID must export only the `_shell` parameter and must refuse other parameters at build time. |
| REQ-FE-021 | A page must read its ID through `useRouteUuid` in `web/src/lib/use-route-id.ts`. |
| REQ-FE-022 | When the route parameter is `_shell`, `useRouteUuid` must take the UUID at the given index from the browser path. |
| REQ-FE-023 | A new dynamic route must add a development rewrite and a matching shell rule in `miramedia/main.py`. |

### Backend serving

`miramedia/main.py` mounts the export at `/` after all API routes. The path comes from `FRONTEND_FILES_DIR`. `MIRAMEDIA_DISABLE_FRONTEND_MOUNT=true` disables the mount.

| ID | Requirement |
|---|---|
| REQ-FE-030 | The backend must serve the matching `_shell` page for a UUID detail path. The rule matches the path without a URL prefix, and it needs an export without `404.html`. The `Dockerfile` deletes that file. |
| REQ-FE-031 | The backend must map a React Server Component payload request under a detail path to the exported `_shell` payload. The mapped file must stay inside the export folder. The rule matches only a path without a URL prefix. |
| REQ-FE-032 | An unknown page path must return the root `index.html`, unless it is an asset, a path under `/api/`, or a path of the arr compatibility routes. |
| REQ-FE-033 | A missing file under `/_next/`, or with a known asset suffix, must return a real 404. This rule prevents a reload loop after an upgrade. |
| REQ-FE-034 | Files under `/_next/static/` must have the header `public, max-age=31536000, immutable`. |
| REQ-FE-035 | HTML files and `.txt` payloads must have the header `no-cache`. |
| REQ-FE-036 | WOFF, WOFF2, ICO, and SVG files outside `/_next/static/` must have the header `public, max-age=604800`. The code sets it only when it sends the uncompressed file. Other icon and font formats, such as `apple-touch-icon.png`, get no cache header. |
| REQ-FE-037 | The backend must serve the Brotli copy of a file, or the gzip copy, when the browser accepts it. Brotli comes first. The `Dockerfile` makes copies of HTML, JavaScript, CSS, JSON, SVG, TXT, and XML files of 1,024 bytes or more. Other files have no copy. |

### URL prefix

| ID | Requirement |
|---|---|
| REQ-FE-040 | To serve the app under a prefix, the operator must build the image with `BASE_PATH` and run it with the same `BASE_PATH`. |
| REQ-FE-041 | The reverse proxy must pass the full path, with the prefix, to the backend. |
| REQ-FE-042 | `misc.frontend_url` must contain the prefix. |
| REQ-FE-043 | Code that sets a raw browser location or a raw image source must add the prefix itself. `withBasePath` in `web/src/lib/auth.ts` does this for locations. Images from the API use `NEXT_PUBLIC_API_URL`, which contains the prefix in the Docker build. `next/link` and the router add the prefix automatically. The login background image breaks this rule. |

## Route map

All page files are under `web/src/app/`. Route groups in parentheses do not change the URL.

Access levels:

- **Public**: no login.
- **User**: an active and verified user.
- **Superuser, page**: the page checks the role and shows a message to other users.
- **Superuser, API**: the page has no role check. The sidebar hides the link, and the API refuses other users.

### Root and dashboard routes

| Route | Page file | Purpose | Access | Main components | Owner |
|---|---|---|---|---|---|
| `/` | `web/src/app/page.tsx` | Redirects to `/dashboard`. | Public | None | This spec |
| `/dashboard` | `web/src/app/(dashboard)/dashboard/page.tsx` | Shows counts, Continue Watching, and trending shows and movies. Counts and the import warning are for superusers. | User | StatCards, ContinueWatchingRow, RecommendedMediaCarousel | [Library](domains/library.md), [streaming](domains/streaming-and-playback.md), [metadata](domains/metadata.md) |
| `/dashboard/account/settings` | `web/src/app/(dashboard)/dashboard/account/settings/page.tsx` | Changes email and password, clears watch history, and manages API tokens. | User | UserSettings, ApiTokens | [Auth](domains/auth.md) |
| `/dashboard/encodes` | `web/src/app/(dashboard)/dashboard/encodes/page.tsx` | Shows the encode queue. Scans, pauses, resumes, cancels, and retries. | Superuser, page | DataList | [Encode](domains/encode.md) |
| `/dashboard/imports` | `web/src/app/(dashboard)/dashboard/imports/page.tsx` | Shows the import queue. Resolves matches, retries, ignores, and scans. | Sidebar link for superusers. Users can read the list, and changes need a superuser. | DataList, ManualMapDialog, ChooseDestinationDialog | [Imports](domains/imports.md) |
| `/dashboard/movies` | `web/src/app/(dashboard)/dashboard/movies/page.tsx` | Lists the movie library. | User | MediaGridControls, VirtualMediaGrid, MediaPagination | [Library](domains/library.md) |
| `/dashboard/movies/[movieId]` | `web/src/app/(dashboard)/dashboard/movies/[movieId]/page.tsx` | Shows one movie with files, subtitles, and torrents. Admin controls are for superusers. | User | MediaDetailHero, MovieSettingsSheet, DataListSection, VideoPlayerDialog | [Library](domains/library.md) |
| `/dashboard/movies/add` | `web/src/app/(dashboard)/dashboard/movies/add/page.tsx` | Browses and searches providers for movies. Superusers add. Other users request when requests are on. | User | AddMediaSearch, AddMediaCard | [Metadata](domains/metadata.md) |
| `/dashboard/notifications` | `web/src/app/(dashboard)/dashboard/notifications/page.tsx` | Lists in-app notifications and marks them read or unread. | User, feature flag | DataList | [Notifications and events](domains/notifications-and-events.md) |
| `/dashboard/requests` | `web/src/app/(dashboard)/dashboard/requests/page.tsx` | Lists media requests. Superusers approve and reject. | User. The sidebar link needs the feature flag. | DataList | [Requests](domains/requests.md) |
| `/dashboard/shows` | `web/src/app/(dashboard)/dashboard/shows/page.tsx` | Lists the show library. | User | MediaGridControls, VirtualMediaGrid, MediaPagination | [Library](domains/library.md) |
| `/dashboard/shows/[showId]` | `web/src/app/(dashboard)/dashboard/shows/[showId]/page.tsx` | Shows one show with seasons, episodes, files, and torrents. Admin controls are for superusers. | User | ShowDetailHero, ShowTreeSection, DeleteConfirmDialog | [Library](domains/library.md) |
| `/dashboard/shows/[showId]/[seasonId]` | `web/src/app/(dashboard)/dashboard/shows/[showId]/[seasonId]/page.tsx` | Redirects to the show page. | User | None | [Library](domains/library.md) |
| `/dashboard/shows/add` | `web/src/app/(dashboard)/dashboard/shows/add/page.tsx` | Browses and searches providers for shows. The add and request rules match the movie page. | User | AddMediaSearch, AddMediaCard | [Metadata](domains/metadata.md) |
| `/dashboard/torrents` | `web/src/app/(dashboard)/dashboard/torrents/page.tsx` | Lists downloads. Superusers add, pause, resume, and delete. | User can read. Changes need a superuser. | DataList, AddTorrentDialog | [Downloads](domains/downloads.md) |
| `/dashboard/watchlists` | `web/src/app/(dashboard)/dashboard/watchlists/page.tsx` | Shows a hub of custom lists, Watch Next, and Upcoming. | User, feature flag | WatchlistsPageShell | [Watchlists](domains/watchlists.md) |
| `/dashboard/watchlists/[watchlistId]` | `web/src/app/(dashboard)/dashboard/watchlists/[watchlistId]/page.tsx` | Shows one custom list. | User, feature flag | WatchlistDetail | [Watchlists](domains/watchlists.md) |
| `/dashboard/watchlists/upcoming` | `web/src/app/(dashboard)/dashboard/watchlists/upcoming/page.tsx` | Shows upcoming library releases, grouped by date. | User, feature flag | UpcomingControls | [Watchlists](domains/watchlists.md) |
| `/dashboard/watchlists/watch-next` | `web/src/app/(dashboard)/dashboard/watchlists/watch-next/page.tsx` | Shows the next downloaded episode of each tracked show and plays it. | User, feature flag | WatchNextDetail, VideoPlayerDialog | [Watchlists](domains/watchlists.md) |

### System routes

| Route | Page file | Purpose | Access | Main components | Owner |
|---|---|---|---|---|---|
| `/dashboard/system` | `web/src/app/(dashboard)/dashboard/system/page.tsx` | Redirects to `/dashboard/system/users`. | User | None | [System](domains/system.md) |
| `/dashboard/system/indexers` | `web/src/app/(dashboard)/dashboard/system/indexers/page.tsx` | Adds, edits, tests, enables, and deletes indexers. Manages mirror URLs. | Superuser, API | DataList, AddIndexerDialog, EditIndexerDialog, ManageUrlsDialog | [Indexers](domains/indexers.md) |
| `/dashboard/system/logs` | `web/src/app/(dashboard)/dashboard/system/logs/page.tsx` | Filters, tails, exports, and clears logs. | Superuser, API | Own table and phone cards | [System](domains/system.md) |
| `/dashboard/system/settings` | `web/src/app/(dashboard)/dashboard/system/settings/page.tsx` | Edits the app settings in 15 tabs. | Superuser, API | SectionTabs, settings tabs | [Configuration](configuration.md) |
| `/dashboard/system/status` | `web/src/app/(dashboard)/dashboard/system/status/page.tsx` | Shows health in 7 tabs. | Superuser, page | SectionTabs, status panels | [System](domains/system.md) |
| `/dashboard/system/users` | `web/src/app/(dashboard)/dashboard/system/users/page.tsx` | Creates, edits, invites, resets, and deletes users. | Superuser, page | DataList | [Auth](domains/auth.md) |

The 15 settings tabs are `general`, `updates`, `metadata`, `torrents`, `indexers`, `scores`, `subtitles`, `imports`, `libraries`, `playback`, `encodes`, `watchlists`, `requests`, `notifications`, and `auth`. The 7 status tabs are `storage`, `database`, `scheduler`, `notifications`, `encode`, `blocked`, and `ignored`. Both pages keep the open tab in the `tab` URL parameter.

### Docs routes

| Route | Page file | Purpose | Access | Main components | Owner |
|---|---|---|---|---|---|
| `/docs/[[...slug]]` | `web/src/app/(docs)/docs/[[...slug]]/page.tsx` | Shows the documentation pages. | Public | Fumadocs DocsPage | This spec |
| `/docs/api-reference` | `web/src/app/(docs)/docs/api-reference/page.tsx` | Shows the interactive API reference. | Public | Scalar API reference | [API](api.md) |

### Login routes

| Route | Page file | Purpose | Access | Main components | Owner |
|---|---|---|---|---|---|
| `/login` | `web/src/app/(login)/login/page.tsx` | Logs in with a password or an OAuth provider. | Public | LoginCard | [Auth](domains/auth.md) |
| `/login/forgot-password` | `web/src/app/(login)/login/forgot-password/page.tsx` | Asks for a password reset email. | Public | Page form | [Auth](domains/auth.md) |
| `/login/reset-password` | `web/src/app/(login)/login/reset-password/page.tsx` | Sets a new password with the `token` URL parameter. | Public | Page form | [Auth](domains/auth.md) |
| `/login/setup` | `web/src/app/(login)/login/setup/page.tsx` | Creates the first administrator while no account exists. | Public | SetupCard, ProviderSetupCard | [Auth](domains/auth.md) |
| `/login/signup` | `web/src/app/(login)/login/signup/page.tsx` | Registers a user, or shows that registration is unavailable. | Public | SignupCard | [Auth](domains/auth.md) |
| `/login/verify` | `web/src/app/(login)/login/verify/page.tsx` | Tells a user that the account waits for activation, and offers logout. | Public | Page card | [Auth](domains/auth.md) |

### Layouts

| Layout | Content |
|---|---|
| `web/src/app/layout.tsx` | Fonts, theme, query client, tooltips with a 300 ms delay, toasts, and web vitals |
| `web/src/app/(dashboard)/layout.tsx` | User provider, auth gate, features provider, sidebar, page area, and mobile tab bar |
| `web/src/app/(login)/layout.tsx` | One column on small screens. From 1024 px, two columns with a background image. |
| `web/src/app/(docs)/layout.tsx` | Fumadocs root and docs layout with a separate style sheet |

| ID | Requirement |
|---|---|
| REQ-FE-050 | An unknown route must show the empty state in `web/src/app/not-found.tsx` with a link to the dashboard. This works in development and on a host that serves `404.html`. The backend sends the root page instead, which opens the dashboard. |
| REQ-FE-051 | A render error in a dashboard page must show the error text, a "Try again" button, and a "Go to dashboard" link. |
| REQ-FE-052 | The dashboard and docs style sheets must stay separate, so that docs styles do not load in the dashboard. |

## Navigation and access

The sidebar is in `web/src/components/nav/app-sidebar.tsx`. The mobile tab bar is in `web/src/components/nav/mobile-tab-bar.tsx`.

| Navigation item | Shown to |
|---|---|
| Dashboard, Shows, Movies | All users |
| Watchlists, Requests | All users when the feature is on |
| Torrents, Imports | Superusers |
| Encodes | Superusers when the feature is on |
| Users, Indexers, Settings, Status, Logs | Superusers, in the System group |
| Notification bell | All users when notifications are on |
| Version update card | Superusers when an update exists |

| ID | Requirement |
|---|---|
| REQ-FE-060 | The sidebar must hide superuser items from other users. |
| REQ-FE-061 | The API must stay the security boundary. A hidden link or a page check must not replace an API permission check. |
| REQ-FE-062 | The app must read feature flags from `/api/v1/features` and keep them fresh for 10 minutes. |
| REQ-FE-063 | When the first feature request fails, all optional features must be off, and the page must show a load failure instead of "disabled". When a later refresh fails, the last loaded flags stay in use. |
| REQ-FE-064 | Below 1024 px, the tab bar must show Home, Shows, Movies, Watchlists, and More. From 1024 px, the tab bar is hidden, also on a touch device. |
| REQ-FE-065 | When watchlists are off, the tab bar must show Torrents in place of Watchlists. |
| REQ-FE-066 | The More item must open the sidebar as a sheet. |
| REQ-FE-067 | The active tab must have the `aria-current` attribute. |
| REQ-FE-068 | Ctrl+B or Cmd+B must toggle the sidebar. On desktop, the app must write the open state to the `sidebar_state` cookie for 7 days. No code reads the cookie, so the sidebar is open again after a reload. |
| REQ-FE-069 | The sidebar must show the version from `/api/v1/system/version` and use the build version when the request fails. |
| REQ-FE-070 | A dismissed update card must stay dismissed in the same browser until a newer version exists. The dismissed version is in the `mm.update.dismissed` local storage key. |
| REQ-FE-071 | The user menu must contain My Account, Documentation, Support, the theme toggle, and Log Out. |
| REQ-FE-072 | Settings and Status must use one tab component. It is a 220 px vertical list from 1024 px, and a horizontal scroll strip below that width. |

## Data layer

### Generated client

Orval reads `web/public/openapi.json` and writes the client to `web/src/lib/api/gen/`. `make openapi` runs both steps. `web/orval.config.ts` holds the configuration.

| ID | Requirement |
|---|---|
| REQ-FE-080 | No person or agent must edit a file in `web/src/lib/api/gen/` by hand. |
| REQ-FE-081 | A change to an API request or response must include a new run of `make openapi`. |
| REQ-FE-082 | Feature code must call the functions in `web/src/lib/api/gen/endpoints/` and take types from `web/src/lib/api/gen/models/`. Event streams, media and image addresses, web vitals, and the log export build their own API addresses. |
| REQ-FE-083 | A generated function must return the success body. It must throw `ApiError` with `status` and `detail` for a 4xx or 5xx response. |
| REQ-FE-084 | An aborted request must keep its `AbortError`. Code must not change it to an `ApiError`. |
| REQ-FE-085 | Code that needs the status or a header of a JSON response, such as `x-total-count`, must use `apiFetchResponse` from `web/src/lib/api/fetch.ts` with the generated URL builder. The log export and the probe requests of the video player use `fetch` directly with an address that they build. |
| REQ-FE-086 | A query function must pass its abort signal to the generated function. |
| REQ-FE-087 | Every API request must send credentials, because the session is a cookie. |
| REQ-FE-088 | The wrapper must report a 401 response to the auth coordinator, except for the logout request. |

### Queries and mutations

| ID | Requirement |
|---|---|
| REQ-FE-090 | The query client must use a stale time of 60 seconds, one retry, and no refetch on window focus. |
| REQ-FE-091 | New query keys for torrents, shows, movies, imports, prune, encode, and diagnostics must use the factories in `web/src/lib/query-keys.ts`. |
| REQ-FE-092 | A mutation must invalidate every query that shows the changed data. For example, a file or torrent change on a show invalidates the show, the show lists, the torrent list, and the dashboard summary. A preference change invalidates only the title detail. "Keep forever" also invalidates the lists and the prune data. |
| REQ-FE-093 | An optimistic change must return to the previous value when the request fails. |
| REQ-FE-094 | A bulk write that sends one request per item must use `bulkMutate` from `web/src/lib/bulk-mutate.ts` with a maximum of 8 requests at the same time. The movie file delete and the delete of the files of one episode must send one request at a time, because the server locks the title. The subtitle search for a show or season uses its own batch function with a maximum of 5. |
| REQ-FE-095 | One failed item in a bulk write must not stop or hide the other items. The result must count successes and failures separately. |
| REQ-FE-096 | Changes of the quality, codec, and subtitle language of a title must run one at a time per field. The latest waiting value wins, and a failure restores the last confirmed value. Continuous download, skip, and "Keep forever" do not use this queue. |
| REQ-FE-097 | A dashboard summary that fails before any counts load must show a failure. The page must not show zero as the count. A failed refresh keeps the last loaded counts and shows no error. |
| REQ-FE-098 | A failed read must not look like an empty list. With cached rows, the error appears above the rows. Without rows, the error replaces the list. Notifications and the Storage tab follow this rule in full, and "Known gaps" names the pages that do not. |
| REQ-FE-099 | The error state of a list must have a Retry button. The watchlist hub, the Encodes tab of the Status page, and the subtitle dialog have none. |
| REQ-FE-335 | A delete that the server refuses with 409 must show the message of the server. `conflictReason` in `web/src/lib/api/error-detail.ts` reads it. |
| REQ-FE-336 | "Reset All" on the Settings page must ask for a confirmation in an app dialog. The focus must return to the button after the reset. |
| REQ-FE-337 | The note field of a request must stop at 5,000 characters. `web/src/lib/request-limits.ts` holds the limit, and it must equal the limit of the API. |

A complex data hook uses three files. The facade is the public hook, one module holds actions, and one module holds observation. `web/src/hooks/use-imports-queue.ts`, `web/src/hooks/use-imports-queue-actions.ts`, and `web/src/hooks/use-imports-queue-observation.ts` are the reference example. New complex hooks must copy this structure.

### Detail pages and prefetch

| ID | Requirement |
|---|---|
| REQ-FE-100 | A show or movie page must load one detail bundle. The bundle must stay fresh for 30 seconds and must not poll. |
| REQ-FE-101 | The torrents on a detail page must use a separate small query. It must poll every 5 seconds only while a torrent is downloading. |
| REQ-FE-102 | A poster link in the show and movie libraries must prefetch the detail bundle after 150 ms of hover or focus. |
| REQ-FE-103 | The page and the prefetch must share the query options in `web/src/lib/api/media-queries.ts`. |
| REQ-FE-104 | The show page must load the files of all open seasons in one batch request. |
| REQ-FE-105 | Without a search, the add pages must load the next provider page when the user scrolls to less than 400 px from the page end. A search result has one page. The pages must remove duplicate titles by external ID. |

## Live updates

The app uses server-sent events for changes and slow polling as a backup. The event names and payloads belong to [notifications and events](domains/notifications-and-events.md).

| View | Event stream | Poll interval |
|---|---|---|
| Torrents | Yes | 5 s while a download is active, 60 s otherwise |
| Imports | Yes | 10 s while a scan runs, 5 s while imports wait, no poll otherwise |
| Encodes | Yes | 5 s while an encode runs, 60 s otherwise |
| Prune settings | No | 10 s while the panel is active |
| Notifications | No | 30 s |
| Status, Scheduled Tasks tab | No | 15 s while the tab is open |
| Status, Notifications tab | No | 5 s while the tab is open |
| Status, Encodes tab | No | 5 s while an encode runs, 60 s otherwise, only while the tab is open |
| Logs | No | 3 s while the tail is on, no poll otherwise |

| ID | Requirement |
|---|---|
| REQ-FE-110 | The torrent, import, and encode list hooks must subscribe through `web/src/hooks/use-event-stream.ts` to `/api/v1/events/stream`. Other lists have no subscription. |
| REQ-FE-111 | The stream must reconnect with a delay that starts at 1 second and grows to a maximum of 16 seconds. |
| REQ-FE-338 | After a reconnect the torrent and import list hooks must fetch their data one time. The server does not replay events. |
| REQ-FE-112 | The torrent and import hooks must combine update events that arrive within 250 ms into one refetch. Torrent create, delete, and refresh events and import refresh events cause a refetch at once. Every encode event also causes a refetch at once. |
| REQ-FE-113 | List and detail polling must stop while the browser tab is in the background. |
| REQ-FE-114 | A download search must read `/api/v1/torrents/search/stream` through `web/src/lib/managed-event-source.ts`. |
| REQ-FE-115 | The managed event source must close on the done event, on abort, and at once when the browser stops the reconnection. After the first lost connection, a timer closes the stream after 10,000 ms. A recovered connection does not stop this timer. |
| REQ-FE-116 | A result from an old search or load must not replace a newer result. The download search uses `web/src/lib/run-generation.ts`, which gives each run a number, and only the current run can write state. Other loads use query keys and abort signals. |
| REQ-FE-117 | A lost stream or failed request must leave the control usable, so that the user can retry. |

## Client authentication

Session rules are in [auth](domains/auth.md). `web/src/lib/auth.ts` and `web/src/lib/auth-generation.ts` hold the client part. `web/src/hooks/use-setup-gate.ts` selects the setup page or the login page. `web/src/components/auth/setup-card.tsx` and `web/src/components/auth/oauth-button.tsx` show the forms and the provider buttons.

| ID | Requirement |
|---|---|
| REQ-FE-120 | The dashboard must show a full-screen loader until it knows the current user. |
| REQ-FE-121 | A visitor without a session must go to `/login`. |
| REQ-FE-122 | A user who is not verified must go to `/login/verify`. |
| REQ-FE-123 | A login or logout must blank the page, advance the auth generation, stop open requests, and clear the query cache before the session changes. |
| REQ-FE-124 | A login or logout must end with a full document load, not a client navigation. |
| REQ-FE-125 | The app must ignore a 401 response from an older auth generation. |
| REQ-FE-126 | Several 401 responses at the same time must cause only one exit to the login page. |
| REQ-FE-127 | A successful login must open `/dashboard`. |
| REQ-FE-128 | The login page must read `/api/v1/auth/metadata` and show only the enabled methods: password login, OAuth providers, and registration. The registration link also needs password login. Until the metadata loads, or when it fails, the page shows only the password form. |
| REQ-FE-129 | The forgot-password page must show the same message whether or not the email exists. |
| REQ-FE-130 | The reset page must send a visitor without a token to `/login`. It must not show or log the token. |
| REQ-FE-131 | A reset request must clear its loading state after every result, so that the user can retry. |
| REQ-FE-132 | While no account exists, `/login` and `/login/signup` must send the visitor to `/login/setup`. When an account exists, `/login/setup` must send the visitor to `/login`. |
| REQ-FE-133 | When the setup status request fails, the login pages must act as if an account exists, so that an install with accounts stays usable. |
| REQ-FE-339 | When the sign-in options do not load, the login page and the setup page must show "Couldn't load sign-in options" with a Retry button (`web/src/components/auth/sign-in-options-alert.tsx`). |

```mermaid
flowchart TD
  A[Open dashboard route] --> B{Current user known?}
  B -- Request pending --> C[Full-screen loader]
  B -- No session --> D[Login page]
  B -- Not verified --> E[Verify page]
  B -- Verified --> F[Dashboard page]
  F -- 401 in current generation --> D
```

## State rules

### URL list state

`web/src/components/data-list/use-list-filters.ts` owns the state of a URL-synced list.

| Parameter | Meaning |
|---|---|
| `f` | Filters, as `facet:value,value` pairs joined by `&`. A leading `!` excludes. |
| `q` | Search text |
| `s` | Sort |
| `g` | Group |
| `p` | Page |
| `ps` | Page size, default 50, maximum 200 |

| ID | Requirement |
|---|---|
| REQ-FE-140 | The URL must be the only committed list state of a URL-synced list. A component must not keep a second committed copy. The Torrents page breaks this rule and copies the page and page size into its own state. |
| REQ-FE-141 | A pending navigation must use `useOptimistic` inside `startTransition`, so that the control reacts at once. |
| REQ-FE-142 | A `popstate` event must mean history traversal. It must discard search text that the user typed but the app did not commit. |
| REQ-FE-143 | A committed list change that differs from the state on the screen must count as external and must discard uncommitted search text. A `popstate` event must do this for every URL. |
| REQ-FE-144 | Search text must commit after 200 ms without typing. |
| REQ-FE-145 | A list change must replace the current history entry and must not scroll the page. |
| REQ-FE-146 | A change of filter, search, sort, or group must return the list to page 1. A change of the group on the Logs page keeps the current page. |
| REQ-FE-147 | The URL must omit default values. |
| REQ-FE-148 | A server-paged list that syncs with the URL must read the page and page size with `readListPagination`, or with `useListFilters` on the page itself, so that the query and the list agree. The Requests list does not sync with the URL and keeps both values in component state. |

### Forms and settings

| ID | Requirement |
|---|---|
| REQ-FE-150 | A failed save must keep the values that the user typed and must show an error. The invitation dialog of the Users page shows no error after a network failure. |
| REQ-FE-151 | A late result must not change a dialog that the user opened again for another item. The user edit dialog enforces this with a session number. Other dialogs do not, and "Known gaps" names them. |
| REQ-FE-152 | The settings page must keep one draft per API section and mark each tab that differs from the server value. One tab can hold more than one section, and the `misc` and `indexers` sections are split between tabs. |
| REQ-FE-153 | A settings save must send only the sections of the changed tabs. It sends every section of such a tab, except that `misc` contains only the values of the changed tabs. A change in Indexers or Scores sends the full `indexers` section. |
| REQ-FE-154 | Only one settings write must run at a time. The controls must be inert during the write. |
| REQ-FE-155 | A failed first settings read must show a retry state. A failed refresh must keep the values and drafts and show a small retry control. |
| REQ-FE-156 | The browser must warn before it closes or reloads a settings page with unsaved changes. No warning appears during a save, or when the user follows a link inside the app. |
| REQ-FE-157 | Settings search must start at 2 characters and show a maximum of 10 results. |
| REQ-FE-158 | The API sends `********` for a stored secret. The secret field must show this value as an empty field without a reveal button. An unchanged mask means that the backend keeps the stored secret. Three fields use a plain password input and show the mask. |
| REQ-FE-159 | Settings must have a reset for one field, a reset for all, and JSON import and export. |

## Shared components

### DataList

`web/src/components/data-list/data-list.tsx` renders the tables for torrents, imports, encodes, requests, notifications, indexers, and users. `web/src/components/data-list/types.ts` holds the contract.

| ID | Requirement |
|---|---|
| REQ-FE-170 | A list must support client paging, or server paging with `onPaginationChange` and `totalCount`. |
| REQ-FE-171 | A list must move to the last page only when the total count is current. |
| REQ-FE-172 | A filter or search change must remove hidden rows from the selection. When no row matches, the selection does not change. |
| REQ-FE-173 | "Select all" must apply to the filtered set. A server-paged list can name this action "Select page". |
| REQ-FE-174 | A list must show different states for no data and for no matches. The no-match state must offer "Clear filters". |
| REQ-FE-175 | Collapsed groups must stay collapsed after a reload when the list sets `collapseStorageKey`. The state is in local storage. The Indexers and Users lists do not set the key. |
| REQ-FE-176 | The list must support these keys: `j`, `k`, and the arrows to move, Shift to extend, `x` to select, Enter to open, `/` to search, Escape to clear, and Ctrl+A or Cmd+A to select all. |
| REQ-FE-177 | List keys must do nothing while a dialog, sheet, select, combobox, or menu is open. |
| REQ-FE-178 | Rows outside the viewport must use `content-visibility: auto` with a known height. The heights are 36 px compact, 44 px default, and 56 px rich. A mobile card uses 72 px. |
| REQ-FE-179 | A selected set must show a bulk bar with its actions and the selected count. On desktop, the bar stays above the rows and its actions are disabled without a selection. On mobile, a bar at the bottom appears with the first selected row. Detail pages use `web/src/components/selection-bar.tsx` for the desktop bar. |

### Media grid and posters

There are three column ladders. The library ladder is for the library pages. The add ladder is for the provider results on the add pages. The row ladder is for dashboard rows that hold a maximum of 5 items.

| Ladder | Base | `sm` | `md` | `lg` | `xl` | `2xl` |
|---|---|---|---|---|---|---|
| Library, `web/src/components/virtual-media-grid.tsx` | 2 | 3 | 3 | 3 | 4 | 5 |
| Add pages, `web/src/app/(dashboard)/dashboard/shows/add/page.tsx` and the movie page | 2 | 3 | 3 | 4 | 5 | 5 |
| Dashboard row, `web/src/components/media-grid-skeleton.tsx` | 2 | 3 | 4 | 5 | 5 | 5 |

| ID | Requirement |
|---|---|
| REQ-FE-190 | The library grid must have a maximum of 5 columns. |
| REQ-FE-191 | Library page sizes must be 20, 50, 100, or 200, with a default of 50. Each size is a multiple of 5, so that the last row of a full page is full at 5 columns, from 1536 px. With 3 or 4 columns, the last row can be incomplete. |
| REQ-FE-192 | A dashboard row must never have more columns than items it can hold. |
| REQ-FE-193 | The library grid must render only the rows near the viewport, with 2 extra rows on each side. |
| REQ-FE-194 | A loading skeleton must use the same column ladder as the grid that it replaces. The add pages break this rule from 1024 px to 1535 px. |
| REQ-FE-195 | A library poster must offer AVIF, then WebP, then JPEG from `/api/v1/static/image/{filename}`, with widths of 200, 300, 400, and 600 px. The JPEG address ends in `.jpeg`, but the stored file ends in `.jpg`, so the JPEG request returns 404. Posters in search results come from the metadata provider in one size. |
| REQ-FE-196 | A poster must have a width, a height, and an aspect ratio, so that the layout does not move. |
| REQ-FE-197 | A poster must load lazily unless the page marks it as a priority image. |

### Dialogs and video player

| ID | Requirement |
|---|---|
| REQ-FE-200 | `web/src/components/ui/responsive-dialog.tsx` must show a dialog on desktop and a bottom drawer on mobile. The drawer height must not exceed 92% of the viewport. |
| REQ-FE-201 | The video player must play the HLS playlist when the server has one and the browser plays HLS. Without native HLS, it must play the playlist through Mediabunny when the file cannot play directly. In all other cases, also after a failure of the server probe or of the playlist in Mediabunny, it must play the file directly. After a failure of the video element, it must try the Mediabunny fallback one time. |
| REQ-FE-202 | The player must load the Mediabunny code only when it uses Mediabunny, for a playlist or for the fallback. |
| REQ-FE-203 | A player failure must offer a file download when the downloads feature is on. |
| REQ-FE-204 | The player must offer to resume when the saved position is 5,000 ms or more and the title is not complete. Continue Watching and Watch Next give the player a position, and it then starts there without a question. |
| REQ-FE-205 | "Start over" must delete the saved progress. |
| REQ-FE-206 | The player must report progress during playback and on pause, seek, end, and close. |
| REQ-FE-207 | Subtitle loading must not delay video playback. |
| REQ-FE-208 | The player must fill the screen below 1024 px. |

## Mobile rules

These requirements restate every mobile rule in `web/AGENTS.md`. Where the code differs, "Known gaps" records the difference.

| ID | Requirement |
|---|---|
| REQ-FE-220 | `useIsMobile()` in `web/src/hooks/use-mobile.ts` must be true when the viewport is narrower than 1024 px, or when the device has a coarse pointer. A phone in landscape stays mobile. |
| REQ-FE-221 | Classes must use `max-lg:` and `lg:` for the same split. |
| REQ-FE-222 | Code must not use `md:` for a layout that must agree with the tab bar or `useIsMobile()`. |
| REQ-FE-223 | Touch density must use the `coarse:` variant from `web/src/app/globals.css`, at every viewport width. |
| REQ-FE-224 | Every control that a user can tap must be at least 44 px on a touch device. "Known gaps" names the smaller controls. |
| REQ-FE-225 | The touch sizes must stay in the shared button, input, checkbox, select, and dropdown menu components. Several other components set their own `coarse:` sizes. |
| REQ-FE-226 | A page must not make a shared control smaller on mobile with its own height class, such as `h-8`. |
| REQ-FE-227 | The dashboard page area must have bottom padding of 3.5 rem plus the safe area below 1024 px, and no such padding from 1024 px. |
| REQ-FE-228 | A fixed bottom element on mobile must sit above the tab bar. The bulk bar uses `bottom-14`. The settings save bar uses 3.5 rem plus the safe area. |
| REQ-FE-229 | A fixed bottom element must use the safe-area tokens on mobile. From 1024 px, the bulk bar must use `lg:bottom-4`, the settings save bar must become static, the tab bar must disappear, and the page area must use `lg:pb-0`. |
| REQ-FE-230 | Each new list column must state its mobile role. The roles are title, subtitle, status, progress, meta, and hidden, with an optional order. |
| REQ-FE-231 | A list must show cards on mobile by default, without the table header. |
| REQ-FE-232 | A list must use the scroll mode only for data that needs a real table. |
| REQ-FE-233 | A mobile card must collapse its actions into a menu. The code does this for every labelled action, also when there is only one, except an action marked as primary. For actions without labels, it collapses more than 1. |
| REQ-FE-234 | The search field in a toolbar must take the full row at the base width and its natural width from `sm`. |
| REQ-FE-235 | The sort and group options of `DataListToolbar` must collapse into a drawer button on mobile. The sort button of the Shows and Movies pages stays a menu. |
| REQ-FE-236 | The primary toolbar action must stay visible on mobile. It can show only an icon, but it must have a screen reader label. |
| REQ-FE-237 | A page that uses `DataListSearchFilter` outside `DataListToolbar` must give the field the full row at the base width. It can pass `basis-full sm:basis-auto`, pass `w-full` with an `sm:` width, or use the wrapper class `TOOLBAR_SEARCH_SLOT_CLASS`. |
| REQ-FE-238 | Dialogs must use `web/src/components/ui/responsive-dialog.tsx`. |
| REQ-FE-239 | A dialog must not have a fixed minimum width at the base size. It must use an `sm:` minimum width and a maximum of 95% of the viewport width. The mobile drawer and the video player below 1024 px use the full width. |
| REQ-FE-240 | A change to the library grid must update both `MEDIA_GRID_COLUMNS_CLASS` and `MEDIA_GRID_BREAKPOINT_COLUMNS`. |
| REQ-FE-241 | The desktop media grid must not exceed 5 columns, because more columns leave an incomplete last row. |
| REQ-FE-242 | A mobile layout change must pass `web/e2e/mobile-layout.spec.ts` in the `mobile` and `mobile-landscape` projects. |
| REQ-FE-243 | No dashboard route must overflow horizontally on a phone. |
| REQ-FE-244 | A browser test of a dashboard page that uses `createWatchlistMockState` must set `state.session.loggedOut = false`, because that fixture starts logged out. The basic mock in `web/e2e/fixtures.ts` starts logged in. |

## Design system

Tokens and themes are in `web/src/app/globals.css`. Base components are in `web/src/components/ui/`.

The folder `design/` holds mockups of every screen in code, with emails, social images, and brand pages. The look "Current" reads the tokens from `web/src/app/globals.css`. The other looks are proposals, and no owner decision selects one. `design/README.md` describes the design lab.

| ID | Requirement |
|---|---|
| REQ-FE-250 | Colors must come from the theme tokens. The palette is neutral grayscale in the oklch color space, except the destructive and chart colors and the dark sidebar accent. Some pages use fixed Tailwind colors, which "Known gaps" records. |
| REQ-FE-251 | The app must support light and dark themes through the `.dark` class. The system theme is the default. |
| REQ-FE-252 | Text must use Geist Sans, and code must use Geist Mono. |
| REQ-FE-253 | The base corner radius must be 0.625 rem. |
| REQ-FE-254 | A status must use the shared map in `web/src/components/ui/status-pill.tsx`, so that one status looks the same on every page. The encode preview and the library badges in the Storage tab do not use the map. |
| REQ-FE-255 | A complete state must use the solid badge, a state in progress or inactive must use the secondary badge, and an error must use the destructive badge. A warning and an unknown status use the secondary badge. The encode preview shows every run status, also a failure, with the secondary badge. |
| REQ-FE-256 | The docs site must map its colors to the app tokens. |
| REQ-FE-257 | Popup motion must use the shared classes in `web/src/components/ui/popup-motion.ts`. |
| REQ-FE-258 | Popup motion must take 100 ms, the bulk bar must take 150 ms, and accordion motion must take 200 ms. |
| REQ-FE-259 | Shared popup motion must be off when the user asks for reduced motion. |

### Accessibility

| ID | Requirement |
|---|---|
| REQ-FE-270 | A button that shows only an icon must have an accessible name. A label, hidden text, or a title can give the name. Several row menus have none. |
| REQ-FE-271 | A `DataList` table must have grid, row, and cell roles, and each row must have its row index. The tables on detail pages have row and cell roles, but no grid role and no row index. |
| REQ-FE-272 | The page loader must have the `status` role. |
| REQ-FE-273 | A control that opens a row must report its state with `aria-expanded`. The mobile card of a list does not. |
| REQ-FE-274 | A loading region must set `aria-busy`. Several regions do not, and "Known gaps" names them. |
| REQ-FE-275 | A list search field must use at least 16 px text on phones, so that iOS does not zoom the page. The code does this only below 640 px. |

oxlint reports jsx-a11y problems as warnings, not errors.

## Docs site

The content is in `web/content/docs/`. `web/src/lib/source.ts` defines the collection. The bundler compiles the MDX, so there is no separate generation step.

| ID | Requirement |
|---|---|
| REQ-FE-280 | The docs must be public under `/docs`. |
| REQ-FE-281 | Search must use a static index that the build writes from `web/src/app/api/search/route.ts`. The browser runs the search. |
| REQ-FE-282 | The API reference must load only in the browser and must follow the site theme. |
| REQ-FE-283 | The API reference must read `NEXT_PUBLIC_OPENAPI_URL`, or `/openapi.json` at the API origin when that value is not set. |
| REQ-FE-284 | A new feature must include an illustrated guide, or an update to the relevant guide, in the same change. |
| REQ-FE-285 | Screenshots must use only the local public-domain demo library. |

The sections are `installation`, `configuration`, `features`, `user-guide`, `advanced-features`, and `contributing-to-miramedia`.

### Screenshot pipeline

`make screenshots` builds the export and captures the images in `web/content/screenshots/`. The scripts are in `web/scripts/screenshots/`. No backend runs. The script answers each API request from fixtures.

| ID | Requirement |
|---|---|
| REQ-FE-290 | Every app route that is not a redirect must have a screenshot scene. The docs routes are exempt. |
| REQ-FE-291 | Every page in `features`, `user-guide`, `configuration`, and `advanced-features` must contain an image with alternative text and have an entry in its `meta.json`. |
| REQ-FE-292 | Every scene must appear in at least one guide. |
| REQ-FE-293 | Capture must run offline with a dark theme, the UTC time zone, a fixed clock, and reduced motion. |
| REQ-FE-294 | The script must replace the saved images only when all scenes succeed. |
| REQ-FE-295 | `make screenshots-check` must compare the checksum in `web/content/screenshots.sha256`. It must not need a browser. |
| REQ-FE-296 | A release commit must include the images and the checksum. |

### Public deployment

`.github/workflows/docs.yml` publishes the docs to GitHub Pages. It runs on a push to `main` that changes `web/`, or by hand. It builds with the prefix `/miramedia`, checks the screenshots, and replaces the root page with a redirect to the docs.

## Tests

[Quality and release](quality-and-release.md) owns the full gate. This section covers the frontend part.

| Command | Purpose |
|---|---|
| `make frontend-bootstrap` | Installs packages and writes the Next.js route types. Run it one time per clone. |
| `make frontend-generate` | Runs `next typegen`. |
| `make tsc` | Checks types. |
| `make frontend-lint` | Runs oxlint and the oxfmt check. |
| `make frontend-test` | Runs vitest without a backend or a browser. |
| `make frontend-build` | Writes the static export. |
| `make frontend-e2e` | Runs the Playwright specs with a fake API. |
| `make frontend-smoke-real` | Runs one Playwright spec against the export, FastAPI, and PostgreSQL. |

| Playwright project | Device | Specs |
|---|---|---|
| `chromium` | Desktop | All except the mobile layout spec |
| `mobile` | iPhone 15 Pro Max size, Chromium engine | Mobile layout |
| `mobile-landscape` | The same phone in landscape | Mobile layout |

There are 100 vitest files. The default environment is Node.js, and 44 files select jsdom.

| ID | Requirement |
|---|---|
| REQ-FE-300 | Unit tests must run without a backend, a database, or a browser. |
| REQ-FE-301 | A unit test must stub the network with `web/src/test-utils/api-fetch.ts` and keep the real generated client. Error and abort handling then stay under test. "Known gaps" names the older tests that do not. |
| REQ-FE-302 | A test of navigation must use `web/src/test-utils/next-router.ts`, which commits navigation in a transition as the App Router does. "Known gaps" names the tests that have their own router double. |
| REQ-FE-303 | A test must check behavior. New tests must not check markup, CSS classes, or snapshots. The two class-string exceptions in "Known gaps" exist now. |
| REQ-FE-304 | A browser test must fail for an API request without a fixture. `web/e2e/fixtures.ts` records the request and returns status 501. The test fails only when it checks that the `unhandled` list is empty. |
| REQ-FE-305 | The browser suite must use port 43117 by default. `PLAYWRIGHT_PORT` changes the port. |
| REQ-FE-306 | The real smoke must log in with a real session and read the dashboard summary. `web/playwright.smoke.config.ts` uses port 43219 by default, and `SMOKE_PORT` changes it. The test server has 240 seconds to start. |
| REQ-FE-307 | CI must run the screenshot check, unit tests, lint, format check, type check, and build. It must run the browser suite and the real smoke in separate jobs. |

## Performance

| ID | Requirement |
|---|---|
| REQ-FE-320 | The app must report CLS, FCP, INP, LCP, and TTFB to `/api/v1/analytics/vitals`. It must use a beacon or a keepalive request. |
| REQ-FE-321 | A failure of the metrics code must not affect the page. |
| REQ-FE-322 | Heavy code must load on demand. This rule applies to settings tabs, the dashboard carousels, the video fallback, the API reference, and the web-vitals library. |
| REQ-FE-323 | The build must optimize imports for lucide-react, fumadocs-ui, and fumadocs-core. |
| REQ-FE-324 | A status tab must fetch its data only while it is open. |
| REQ-FE-325 | Long libraries must use server paging and window virtualization. |

No code enforces a bundle size limit or a target value for a web vital.

## Known hazards

| ID | Requirement |
|---|---|
| REQ-FE-330 | A developer must not start a second `next dev` on the host while the development web container runs. Both processes use `web/.next`, and the second process deletes the manifests of the first. |
| REQ-FE-331 | To run browser specs while the container runs, a developer must set `PLAYWRIGHT_PORT=5555`, so that Playwright uses the container server. |
| REQ-FE-332 | A developer must restart the web container after adding a route folder. |
| REQ-FE-333 | A developer must not link `web/node_modules` into another worktree with a symbolic link. |
| REQ-FE-334 | A fixed-size page or row must not have more columns than its items can fill. |

## Known gaps

### Defects

| Path | Gap |
|---|---|
| `web/src/components/web-vitals.tsx` | The endpoint ignores `NEXT_PUBLIC_API_URL` and the URL prefix, so metrics do not reach an app under a prefix. |
| `web/src/app/(login)/layout.tsx` | The background image source has no URL prefix. The Next.js guide says that the app must add it. The visible result is Not verified. |
| `web/src/app/(dashboard)/dashboard/system/settings/use-settings-editor.ts` | On settings import, Cancel in the browser prompt means "merge", so the user cannot stop the import there. |
| `web/src/app/(dashboard)/dashboard/system/settings/use-settings-editor.ts` | A server refresh can overwrite an unsaved draft in a changed section. Only the `misc` values merge the two. They appear in the General, Libraries, and Torrents tabs. |
| `web/src/components/data-list/use-list-hotkeys.ts` | The `f` and `c` keys map to actions that the list does not handle. The `f` key also blocks the browser default. |
| `web/src/components/ui/button.tsx` | Small buttons are 40 px and extra-small buttons are 36 px on touch devices. The small select in `web/src/components/ui/select.tsx` is 40 px. The rule is 44 px. |
| `miramedia/main.py` | With `BASE_PATH` set, the 404 handler compares the path with the prefix to rules without it. A reload of a detail page then opens the dashboard, and a payload request for a detail page fails. |
| `miramedia/main.py` | An SVG file that goes out as a Brotli or gzip copy has no cache header. |
| `miramedia/main.py` | The backend never shows the not-found page. An unknown address opens the dashboard. |
| `web/src/components/ui/sidebar.tsx` | No code reads the `sidebar_state` cookie, so a collapsed sidebar opens again after a reload. |
| `web/src/app/(dashboard)/dashboard/watchlists/page.tsx` | A failed feature request shows an empty watchlist hub instead of a failure. A failed Watch Next or Upcoming read shows 0 items. The list error has no Retry button. |
| `web/src/hooks/use-media-preferences.ts` | A metadata refresh does not invalidate the library lists, so a card can show the old name, year, or rating. |
| `web/src/lib/managed-event-source.ts` | A connection that recovers does not cancel the timer, so a healthy download search can stop 10 seconds after a short interruption. |
| `web/src/app/(dashboard)/dashboard/shows/page.tsx` | A failed refresh replaces the cached rows with the error. The Movies, Torrents, Requests, Indexers, Encodes, and Users pages do the same. |
| `web/src/app/(dashboard)/dashboard/system/logs/page.tsx` | A failed first read shows "No logs yet" below the error. |
| `web/src/hooks/use-imports-queue.ts` | A failed refresh with cached rows shows no error on the Imports page. |
| `web/src/app/(dashboard)/dashboard/torrents/page.tsx` | The page keeps a second copy of the page and page size in component state. |
| `web/src/hooks/use-indexer-sites.ts` | A late save of an indexer or its mirrors closes a dialog that the user opened for another indexer. The mapping dialog of the Imports page and the user delete dialog have the same defect. |
| `web/src/components/torrents/add-torrent-dialog.tsx` | A late parse result changes the dialog after the user closes it or opens it again. |
| `web/src/app/(dashboard)/dashboard/system/settings/page.tsx` | A link inside the app discards unsaved settings without a warning. |
| `web/src/app/(dashboard)/dashboard/system/settings/tabs/general-tab.tsx` | The Cloudflare API token and the Firecrawl key use a plain password input that contains the mask. Text that a user adds to the mask is saved as the new secret. The API key in `web/src/components/providers/edit-indexer-dialog.tsx` has the same defect. |
| `web/src/components/data-list/use-list-selection.ts` | A filter without a match keeps the hidden rows selected. |
| `web/src/components/media-picture.tsx` | The JPEG fallback asks for `.jpeg`, but the backend stores `.jpg`. A browser without AVIF and WebP shows the placeholder instead of the poster. |
| `web/src/app/(dashboard)/dashboard/system/status/encode-panel.tsx` | The error state has no Retry button. The subtitle dialog in `web/src/components/subtitle-search-dialog.tsx` has the same defect. |
| `web/src/app/(dashboard)/dashboard/system/logs/page.tsx` | A change of the group keeps the current page. |
| `web/src/app/(dashboard)/dashboard/system/users/page.tsx` | After a network failure, the invitation, delete, password reset, and bulk activation actions show no error. |
| `web/src/components/section-tabs.tsx` | The component sets its own `coarse:` size. The search filter, selection bar, media grid controls, dashboard header, and several dialogs do the same. The rule keeps these sizes in the shared components. |
| `web/src/app/(dashboard)/dashboard/shows/add/page.tsx` | From 1024 px to 1535 px, the skeleton has one column less than the result grid. The movie add page is the same. |
| `web/src/components/ui/switch.tsx` | The switch, the clear and filter buttons in search fields, the reveal button of a secret, and the reset button of a setting are smaller than 44 px on touch devices. |
| `web/src/app/(dashboard)/dashboard/system/logs/page.tsx` | Fixed Tailwind colors such as red, yellow, and green appear here and on the login, library, import, and download screens. |
| `web/src/components/encode/encode-preview-panel.tsx` | The run status uses the secondary badge for every result, also for a failure. |
| `web/src/app/(dashboard)/dashboard/system/users/page.tsx` | The row menu button has no accessible name. The row menus for requests, movie files, movie torrents, show torrents, episodes, imports, and indexers have the same defect. |
| `web/src/components/data-list/data-list-section.tsx` | The tables on detail pages have no grid role and no row index. Header cells of all lists have no role. |
| `web/src/components/data-list/data-list-card-row.tsx` | A card that opens on tap does not report its state with `aria-expanded`. |
| `web/src/components/data-list/data-list-search-filter.tsx` | The search text is 14 px from 640 px, so iOS can zoom the page on a phone in landscape. |

### Missing or partial behavior

- The Settings, Indexers, Logs, Imports, and Torrents pages have no role check. A user who opens the URL sees errors or a read-only list.
- The mobile tab bar shows Torrents to every user when watchlists are off, although the sidebar shows it only to superusers.
- The Shows, Movies, and Requests pages, and the watchlist hub, keep filters in component state. A reload or a shared link loses them.
- The Logs page uses its own URL parameters and adds history entries. It does not use the shared list state.
- Request search covers only the current page. Torrent search loads the full list in the browser.
- Login always opens the dashboard. It does not return to the page that the visitor asked for.
- Many older queries use literal key arrays instead of the key factories.
- Settings import, the scan cache reset in the Imports settings tab, the password reset on the Users page, API token revocation, and several actions on the Imports page use the browser `confirm` prompt instead of an app dialog.
- A touch device with a viewport of 1024 px or more gets the mobile layout without the tab bar. The header button opens the sidebar there.
- The loading skeletons of `web/src/components/data-list/data-list-skeleton.tsx` and `web/src/components/media-grid-skeleton.tsx` do not set `aria-busy`. The first load of the Settings page, the Scheduled Tasks and Encodes tabs of the Status page, and the API token list also do not set it.
- `web/e2e/mobile-layout.spec.ts` opens 14 URLs. It does not open the watchlist, notification, account, user, indexer, add, or movie detail pages.

### Unused code

- No production code imports `web/src/lib/debounced-invalidate.ts`. The torrent and import hooks have their own 250 ms timers.
- No code imports `web/src/lib/api/server.ts`. It needs request cookies, which a static export does not have.
- No code imports these files in `web/src/components/ui/`: accordion, context-menu, hover-card, input-otp, menubar, pagination, radio-group, resizable, scroll-area, slider, and toggle-group.

### Differences between docs and code

| Document | Difference |
|---|---|
| `web/AGENTS.md` | It says that more than 2 card actions collapse. The code collapses more than 1. |
| `web/AGENTS.md` | It lists 4 mobile roles. The code also has `status` and `progress`. |
| `web/AGENTS.md` | It names Logs as the scroll-mode list. Logs has its own phone cards, and no list uses the scroll mode. |
| `web/AGENTS.md` | It says to use the responsive dialog. 14 production files import the desktop dialog directly. |
| `web/AGENTS.md` | It says that filters collapse into a drawer. Only sort and group collapse, and filters stay in the search field. |
| `web/AGENTS.md` | It says that the mobile spec covers every dashboard route. The spec covers part of them. |
| `web/vitest.config.mts` | Its comment says that there are no DOM tests. 44 test files use jsdom. |

### Tests that differ from the rules

- `web/src/components/watchlists/watchlist-playback.test.tsx` replaces the generated client. `web/src/hooks/use-watchlists.test.ts` and `web/src/lib/api/fetch.test.ts` use their own network stub.
- `web/src/app/(dashboard)/dashboard/system/status/status.test.tsx`, `web/src/app/(dashboard)/dashboard/system/logs/log-search-navigation.test.tsx`, and `web/src/hooks/use-imports-search.test.tsx` have their own router double.
- `web/e2e/mobile-layout.spec.ts`, `web/e2e/system-nav.spec.ts`, and `web/e2e/animations.spec.ts` do not check the `unhandled` list, so a missing fixture does not make them fail.

### Tests that check classes

`web/src/components/data-list/data-list-card-row.test.tsx` and `web/src/components/virtual-media-grid.test.ts` check class strings. No vitest or Playwright file uses a snapshot. The rule against markup tests is an owner rule (local plan). No public document states it.

### Not verified

- This work did not run the app, the tests, or a build. All statements come from reading the code.
- No recorded check of the live app with a screen reader exists in the material that this work read.

## Future direction

Status values: **Planned** means that a design exists and work started. **Candidate** means that a design or a recorded idea exists and no work started. No item has a date.

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-FE-01 | Discover page. One page at `/dashboard/discover` finds, requests, and adds titles. It has a Shows tab, a Movies tab, and one search field. Without a search it shows trending titles. It uses the current search and recommendation routes and the current add card. The sidebar gets a Discover item, and the "More recommendations" link opens the page. The first slice changes only the frontend. Open decisions: keep or rename the add pages, the first tab, the add button for users who can only request, and a combined search. | Candidate | Design 312 and Plan 363 (local plans) |
| FUT-FE-02 | Smart collections. A user saves the current library filter as a private collection and opens it later. A collection has 1 to 32 rules that must all match, and a user has a maximum of 50 collections. The frontend needs a save action in the grid and collection pages. [Library](domains/library.md) owns the rules. Open decisions: quality rules, OR groups, and sharing. | Candidate | Design 313 and Plan 364 (local plans) |
| FUT-FE-03 | Split the movie detail page. `web/src/app/(dashboard)/dashboard/movies/[movieId]/client-page.tsx` has 1,092 lines. The show page already uses one data hook and separate components. The movie page gets the same structure, and its behavior does not change. | Candidate | Plan 501 (local plan) |
| FUT-FE-04 | Saved list views. A user saves the filter, sort, and group of a list. Most of the shared list design is built, and this part remains. Open decision: browser storage or server storage. | Planned | Unified list design (local plan) |
| FUT-FE-05 | Virtual scrolling for long lists. Lists now use pages and `content-visibility`. Build this item only if a measurement shows that they are not sufficient. | Candidate | Unified list design (local plan) |
| FUT-FE-06 | Accessibility review. Check the focus and `aria-hidden` warnings that shared drawers caused in October 2026, then test the main flows with a screen reader. The warnings are not reproduced since then. | Candidate | Mobile UI report (local report) |
| FUT-FE-07 | One generated docs page per API endpoint. The present reference is one interactive page. Open decision: whether to add the pages at all. | Candidate | Scalar API docs plan (local plan) |
| FUT-FE-08 | Mirror health in the mirror dialog. The dialog marks a failing mirror and shows its failure count. The view shows only the state of one process, and the UI must say so. [Indexers](domains/indexers.md) owns the rules. | Candidate | Design 553 (local plan) |
| FUT-FE-09 | Operator view for release feeds. A superuser sees feed items and the decision for each one. Feeds observe releases now, and the browser has no view of them. [Feeds](domains/feeds.md) owns the rules. | Planned | Design 385 (local plan) |
| FUT-FE-10 | Quality upgrade controls. Settings get a toggle, and each movie gets its own controls. The movie part of the backend exists, but no route changes the per-movie fields. [Downloads](domains/downloads.md) owns the rules. | Planned | Design 309 (local plan) |
| FUT-FE-11 | Confirmation for a flagged release title. The API rejects a release name that looks like an executable. A superuser can confirm a dialog and override the check for one download. File content checks still apply. [Downloads](domains/downloads.md) owns the rule. | Candidate | Design 536 (local plan) |
| FUT-FE-12 | Private calendar subscriptions. A user creates, rotates, and revokes a calendar link for the upcoming list. The app shows the full link one time. [Watchlists](domains/watchlists.md) owns the rules. Open decision: place the controls in Account settings or on the Upcoming page. | Candidate | Design 320 (local plan) |
| FUT-FE-13 | Notifications per user. Each user gets a separate read and deleted state, live updates, and an unread count. [Notifications and events](domains/notifications-and-events.md) owns the rules. | Candidate | Design 311 (local plan) |
| FUT-FE-14 | Webhook settings form. The notifications tab gets a form with a hidden secret and a test action. Status gets a delivery health row. The backend transport exists, but the provider does not. [Notifications and events](domains/notifications-and-events.md) owns the rules. | Planned | Plan 239 (local plan) |
| FUT-FE-15 | Review view for viewing sync. An operator sees proposed changes and quarantined items. The backend stores them, but it has no route for them. [Viewing sync](domains/viewing-sync.md) owns the rules. | Planned | Design 386 (local plan) |
| FUT-FE-16 | CSV export of the encode preflight result. [Encode](domains/encode.md) owns the content. Open decision: whether the slice is worth the extra file reads. | Planned | Design 578 (local plan) |
| FUT-FE-17 | Storage repairs. The Storage tab in Status offers one repair at a time, with a fresh check, a confirmation, and an audit record. Integrity rows then leave the Imports page. [System](domains/system.md) owns the rules. Open decision: which repairs to allow. | Planned | Design 387 (local plan) |
| FUT-FE-18 | Usenet controls. The Download button is disabled for a Usenet result when no client exists. A later slice lets the user upload an `.nzb` file of up to 5 MiB. [Downloads](domains/downloads.md) owns the rules. | Planned | Design 319 (local plan) |
| FUT-FE-19 | Frontend package update. One open pull request updates 11 npm packages, including TypeScript 7.1 and Next.js 16.5.3. Read the Next.js guide before the update. | Candidate | Pull request 64 |
| FUT-FE-20 | Calendar alias. The old address `/dashboard/calendar` opens the Upcoming page. Open decision: whether the alias is still needed. | Planned | Private watchlists plan (local plan) |

### Open questions

- Do saved list views belong in the server or in the browser?
- Can a user choose the row density of a list?
- Are server pages and `content-visibility` sufficient for long lists?
- Does the Discover page replace the two add pages, or do the add pages stay as links?
- Must superuser pages check the role themselves, or is a clear message for a 403 response sufficient?
- Must login return the visitor to the requested page?
