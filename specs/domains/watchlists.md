# Watchlists

| | |
|---|---|
| Status | Shipped. On by default. |
| Code | `miramedia/watchlists/`, `web/src/app/(dashboard)/dashboard/watchlists/`, `web/src/components/watchlists/`, `web/src/hooks/use-watchlists.ts`, `web/src/lib/watchlists.ts`, `web/src/lib/upcoming.ts` |
| API prefix | `/api/v1/watchlists` |
| Baseline | Version 1.2.0 |

## Purpose

Watchlists help a user decide what to watch. Each user can create private lists of movies, shows, and episodes, and can set the order of the items. The Watchlists hub also shows two built-in lists, Watch Next and Upcoming. For the system, a watchlist entry is also a signal that a title is wanted, because prune can protect listed titles.

## Scope and ownership

This domain owns:

- Custom lists and their items: the tables `watchlist` and `watchlist_item`, the service, and the routes.
- The resolution of a list item to a title, a poster, a file to play, a watched state, and, for a show, the next episode.
- The automatic removal of watched items from custom lists (`miramedia/watchlists/auto_remove.py`).
- The `[watchlists]` and `[watchlists.native]` settings and the feature gates in `miramedia/watchlists/dependencies.py`.
- The route `/api/v1/watchlists/upcoming` and the Watchlists screens.

This domain does not own:

| Item | Owner |
|---|---|
| The Watch Next query and its route `/api/v1/playback/watch-next`. The code is in `miramedia/playback/`. | [streaming and playback](streaming-and-playback.md) |
| Playback progress, the watched state, and the table `media_watch_state`. | [streaming and playback](streaming-and-playback.md) |
| The Upcoming query, its date window, and its limits. The code is in `miramedia/upcoming/`. | [library](library.md) |
| Movies, shows, seasons, episodes, and their files. | [library](library.md) |
| The prune rule that protects listed titles. | [prune](prune.md) |
| The import of watched state from other servers. | [viewing sync](viewing-sync.md) |
| The feature flag route `/api/v1/features`. | [API](../api.md) |

There is no external watchlist source. `[watchlists.native]` is the only backend section. The code does not import lists from another service.

## Concepts

| Term | Meaning |
|---|---|
| Custom list | A private list that one user creates, names, and orders. It is one row in `watchlist`. |
| Built-in list | Watch Next or Upcoming. The system computes it on each read. It has no row in `watchlist`. |
| Item | One entry on a custom list. It points to exactly one movie, show, or episode. |
| Media kind | `movie`, `show`, or `episode`. |
| Position | The integer that orders the items of one list. Lower comes first. Positions can have gaps. |
| Owner | The user in `watchlist.user_id`. Only the owner can read or change the list. |
| Next episode | For a show item: the first regular episode that is not watched, is not skipped, and has an imported file. |
| Watch Next | The built-in list with at most one next episode for each show that the user started. |
| Upcoming | The built-in list of episode air dates and movie release dates in a date window. |
| Hub | The page `/dashboard/watchlists` that shows one card per list. |
| Cover | The poster of the item with the lowest position. |

## Data model

### `watchlist`

Source: `miramedia/watchlists/models.py` (`Watchlist`). Migration: `alembic/versions/l0a1b2c3d4e5_add_private_watchlists.py`.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | List ID. | Primary key. |
| `user_id` | UUID | Owner. | Not null. References `user.id`, `ON DELETE CASCADE`. |
| `name` | varchar(255) | List name. The service limits it to 80 characters. | Not null. Unique per user, without regard to case. |
| `description` | varchar(2000) | Optional text. The service limits it to 500 characters. | Null when empty. |
| `created_at` | timestamptz | Creation time. | Not null. Default `now()`. |
| `updated_at` | timestamptz | Time of the last change to the list or its items. | Not null. Default `now()`. |

The unique index `uq_watchlist_user_name_lower` covers `user_id` and `lower(name)`.

### `watchlist_item`

Source: `miramedia/watchlists/models.py` (`WatchlistItem`). The same migration creates it.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Item ID. | Primary key. |
| `watchlist_id` | UUID | Parent list. | Not null. References `watchlist.id`, `ON DELETE CASCADE`. |
| `position` | integer | Order in the list. | Not null. Unique per list. |
| `movie_id` | UUID | Movie target. | References `movie.id`, `ON DELETE CASCADE`. |
| `show_id` | UUID | Show target. | References `show.id`, `ON DELETE CASCADE`. |
| `episode_id` | UUID | Episode target. | References `episode.id`, `ON DELETE CASCADE`. |
| `created_at` | timestamptz | Time of the add. | Not null. Default `now()`. |

Constraints and indexes:

- The check `watchlist_item_media_xor` requires exactly one of `movie_id`, `show_id`, and `episode_id`.
- `uq_watchlist_item_list_position` makes `watchlist_id` and `position` unique together. The check is immediate, not deferred.
- `uq_watchlist_item_list_movie`, `uq_watchlist_item_list_show`, and `uq_watchlist_item_list_episode` are partial unique indexes. They allow each target only once per list.

Neither table has a state column.

## Behavior

### Ownership

All list operations take the user ID from the authenticated user. The client cannot send an owner. The repository puts the user ID in the query, so a list of another user looks the same as a missing list. A superuser has no extra access.

| ID | Requirement |
|---|---|
| REQ-WL-001 | Every custom list must belong to exactly one user. |
| REQ-WL-002 | Every route that reads or changes one list must find that list with a filter on both the list ID and the ID of the authenticated user. The list route and automatic removal filter on the user ID only. Exception: prune reads the items of all users (see "Prune protection"). |
| REQ-WL-003 | A request for a list of another user must return the same status as for a missing list. The status is 404, unless a check of the input fails first with 409 or 422. |
| REQ-WL-004 | A superuser must not get access to lists of other users through these routes. |
| REQ-WL-005 | A response must not contain the owner ID. |
| REQ-WL-006 | The deletion of a user must delete the lists and items of that user. The database cascade does this. |

### List custom lists

`WatchlistRepository.list_summaries` returns all lists of the user with an item count and a cover. The result has no pagination.

| ID | Requirement |
|---|---|
| REQ-WL-010 | The list route must return the lists in ascending order of name. |
| REQ-WL-011 | Each summary must contain the item count. An empty list must have the count 0. |
| REQ-WL-012 | The cover must be the poster of the item with the lowest position. For an episode item, the cover must be the poster of its show. |
| REQ-WL-013 | An empty list must have a null cover. |

### Create a list

1. The schema rejects a name outside 1 to 255 characters and a description over 2000 characters.
2. The service trims the name and the description.
3. The service checks the tighter limits and the unique name.
4. When `max_lists_per_user` is above 0, the repository locks the `user` row, checks the name again, and counts the lists.
5. The repository inserts the row and commits. A unique violation at commit becomes a conflict.
6. The response is the full list detail with status 201.

| ID | Requirement |
|---|---|
| REQ-WL-020 | The service must trim the name. The trimmed name must have 1 to 80 characters. Otherwise the response must be 422. A name with more than 255 characters before the trim must also return 422. |
| REQ-WL-021 | The service must trim the description. The trimmed description must have at most 500 characters. Otherwise the response must be 422. A description with more than 2000 characters before the trim must also return 422. |
| REQ-WL-022 | A description that is empty after the trim must be stored as null. |
| REQ-WL-023 | A name that the same user already uses, without regard to case, must return 409. |
| REQ-WL-024 | Two users must be able to use the same list name. |
| REQ-WL-025 | When `max_lists_per_user` is above 0 and the user has at least that many lists, a create with a new name must return 422. |
| REQ-WL-026 | Parallel creates by one user must not pass the list limit. The lock on the `user` row enforces this. |
| REQ-WL-027 | At the list limit, a duplicate name must return 409 and not the limit error. |
| REQ-WL-028 | A limit of 0 or less must mean no limit. |

### Rename a list and change the description

`PATCH` changes only the fields that apply. An omitted description differs from a null description.

| Input | Effect on the field |
|---|---|
| `name` omitted or null | The name does not change. |
| `name` with text | The name is trimmed, checked, and replaced. |
| `description` omitted | The description does not change. |
| `description` null | The description is cleared. |
| `description` with only spaces | The description is cleared. |
| `description` with text | The description is trimmed, checked, and replaced. |

| ID | Requirement |
|---|---|
| REQ-WL-030 | An omitted `description` must keep the stored value. |
| REQ-WL-031 | An explicit null or a blank `description` must clear the stored value to null. |
| REQ-WL-032 | A null or omitted `name` must keep the stored name. |
| REQ-WL-033 | A rename to a name that another list of the same user has must return 409. A rename that changes only the case of the same list must work. |
| REQ-WL-034 | A successful update must set `updated_at`, also when no field changes. |

### Delete a list

| ID | Requirement |
|---|---|
| REQ-WL-040 | A delete by the owner must remove the list and its items and return 204. |
| REQ-WL-041 | A delete must not change library titles, files, playback progress, or the watched state. |

### Add an item

1. The service checks that the movie, show, or episode exists in the library.
2. The repository locks the list row.
3. If the target is already on the list, the route returns the existing item with status 200.
4. If `max_items_per_list` is above 0, the repository checks the item count.
5. The new item gets the highest position plus 1. The first item gets position 0.
6. The repository sets `updated_at` on the list and commits. The route returns 201.

| ID | Requirement |
|---|---|
| REQ-WL-050 | An item must point to a title that exists in the library. An unknown target must return 404. |
| REQ-WL-051 | A new item must go to the end of the list. |
| REQ-WL-052 | An add of a target that is already on the list must not create a second item. It must return the existing item with status 200. |
| REQ-WL-053 | An add that creates an item must return status 201. |
| REQ-WL-054 | When `max_items_per_list` is above 0 and the list has at least that many items, an add of a new target must return 422. A repeated add of an existing target must still return 200. |
| REQ-WL-055 | The add, the reorder, and the remove of items on one list through the item routes must run one at a time. The lock on the list row enforces this. Automatic removal does not take this lock. |
| REQ-WL-056 | One list must be able to hold movies, shows, and episodes together. |

### Reorder items

The client sends the full list of item IDs in the new order. The repository checks the IDs after it holds the lock. It then writes temporary positions above all current positions, and writes the final positions 0 to n-1. The two steps are necessary because the unique index is immediate and removals leave gaps.

| ID | Requirement |
|---|---|
| REQ-WL-060 | `item_ids` must contain every current item of the list exactly once. Otherwise the response must be 422 and the order must not change. |
| REQ-WL-061 | `item_ids` must have 1 to 10,000 entries. |
| REQ-WL-062 | A successful reorder must set the positions to 0 to n-1 without gaps and return the full detail. |
| REQ-WL-063 | A reorder must work when earlier removals left gaps in the positions. |

### Remove an item

| ID | Requirement |
|---|---|
| REQ-WL-070 | A remove must match both the item ID and the list ID. An item of another list must return 404. |
| REQ-WL-071 | A remove through the item route must take the lock on the list row before it deletes the item. Automatic removal and the deletion of a library title do not take this lock. |
| REQ-WL-072 | A remove must not renumber the other items. |
| REQ-WL-073 | A remove that finds no item must roll back its transaction. |
| REQ-WL-074 | The deletion of a movie, a show, or an episode from the library must delete the items that point to it. |

### Resolve items for display

`WatchlistRepository.get_detail` loads the items in position order and resolves them in batches per media kind. The result is specific to the owner.

For a movie or an episode, the repository picks one file:

1. Only files with `import_status` equal to `imported` count.
2. A file with unfinished progress of this user comes first. The newest progress wins.
3. Then the file with the newest `imported_at` wins.
4. The file ID breaks a tie.

The watched state of a movie or an episode has two sources. A manual row in `media_watch_state` wins, whether it says watched or not watched. Without a manual row, any completed progress of the user means watched, and `watched_at` is the newest update time of such progress.

For a show, the repository picks the next episode. It uses the same watched rule and the same file rule.

| `show_status` | Meaning |
|---|---|
| null | `next_episode` has a value. |
| `no_downloaded_episode_available` | No regular episode that is not skipped has an imported file. |
| `all_available_episodes_watched` | Imported episodes exist, and all of them are watched. |

| ID | Requirement |
|---|---|
| REQ-WL-080 | Items must return in ascending order of position. |
| REQ-WL-081 | A manual watched state must win over completed progress. |
| REQ-WL-082 | `file_id` must be null when the target has no imported file. For a show item, `file_id` must always be null. The file is in `next_episode`. |
| REQ-WL-083 | The next episode of a show must be the lowest season number and then the lowest episode number among the candidates. |
| REQ-WL-084 | The next episode must skip season 0, skipped episodes, watched episodes, and episodes without an imported file. An earlier missing episode must not block a later one. |
| REQ-WL-085 | A show item must return a next episode also when the user did not start the show. |
| REQ-WL-086 | A show item must always report `watched` as false. The state is in `show_status`. |
| REQ-WL-087 | `watch_next_include_specials` must not change the next episode of a show item. Season 0 is always excluded there. |

### Watch Next

Watch Next is not a stored list. `PlaybackRepository.list_up_next` in `miramedia/playback/repository.py` computes it for `/api/v1/playback/watch-next`. This domain supplies the feature gate, the default for specials, and the screen. See [streaming and playback](streaming-and-playback.md) for the route contract.

The query works in this order:

1. Find the started shows. A show is started when the user has playback progress or a row in `media_watch_state` for at least one of its episodes. A manual "not watched" row also counts.
2. Compute the watched state of each episode. A manual row wins. Otherwise completed progress means watched.
3. Pick one imported file per episode with the same file rule as for list items.
4. Keep episodes that are not watched and not skipped.
5. For each show, take the lowest season and episode number.
6. Sort by the last activity, newest first, and then by show name.

| ID | Requirement |
|---|---|
| REQ-WL-090 | Watch Next must return at most one episode per show. |
| REQ-WL-091 | A show without viewing activity of the user must not appear, also when the show is on a custom list. |
| REQ-WL-092 | Season 0 must be excluded, both from activity and from candidates, unless specials are included. |
| REQ-WL-093 | The query parameter `include_specials` must win over `watch_next_include_specials`. |
| REQ-WL-094 | The `limit` parameter must accept 1 to 200. The default must be 20. |
| REQ-WL-095 | When Watch Next is disabled, the route must return 503. |
| REQ-WL-096 | A change to custom lists must not change Watch Next. |

### Upcoming

The route `/api/v1/watchlists/upcoming` is in the watchlists router. `UpcomingService` in `miramedia/upcoming/service.py` computes the result. See [library](library.md) for that module. The division of work is:

| Part | Module |
|---|---|
| Route, authentication, feature gate, and the mapping of a bad window to 422 | `miramedia/watchlists/router.py` |
| Window, two queries, merge, cap, and truncation flag | `miramedia/upcoming/` |
| Default window values | `miramedia/watchlists/config.py` |
| Range picker, search, filters, sort, and date groups | `web/src/lib/upcoming.ts` and `web/src/components/watchlists/upcoming-controls.tsx` |

The result covers the whole library of the instance. It is the same for every user.

| ID | Requirement |
|---|---|
| REQ-WL-100 | Any active, verified user with a session must be able to read Upcoming when the feature is on. |
| REQ-WL-101 | Without `start` and `end`, the window must run from today minus `upcoming_default_past_days` to today plus `upcoming_default_future_days`. Today is the date in the configured time zone of the server. |
| REQ-WL-102 | With only one bound, the other bound must use the code defaults of 0 days back and 30 days ahead, not the configured values. |
| REQ-WL-103 | An `end` before `start` must return 422. The check runs after the default of REQ-WL-102 fills a missing bound, so a single `end` before today or a single `start` more than 30 days ahead also returns 422. |
| REQ-WL-104 | A requested window longer than 366 days must be cut to 366 days after `start`. |
| REQ-WL-105 | The result must exclude skipped movies, skipped shows, skipped seasons, skipped episodes, and items without a date. |
| REQ-WL-106 | The result must sort by date and then by title, without regard to case. |
| REQ-WL-107 | The result must have at most 100 items. `truncated` must be true when the service cut the result, and also when one source returns exactly 100 rows. |
| REQ-WL-108 | When a source returns 100 rows, the service must drop all items from the date of its last row onward, also items of the other source. When both sources return 100 rows, the earlier of the two dates applies. When no item is before that date, the service must keep the items of that date and drop only later items. |

### Automatic removal of watched items

`miramedia/watchlists/auto_remove.py` removes items when `auto_remove_watched` and custom lists are both on. The playback service calls it. No task and no scan calls it, so items that were watched earlier stay on the lists.

| Event in playback | Items removed from all lists of that user |
|---|---|
| Playback progress becomes completed | The movie item or the episode item. |
| The user marks a movie or an episode as watched | The movie item or the episode item. |
| The user marks a season as watched | The episode items of the marked episodes. |
| The user marks a show as watched | The episode items of the marked episodes and the show item. |

| ID | Requirement |
|---|---|
| REQ-WL-110 | With `auto_remove_watched` off, a watched event must not change any list. |
| REQ-WL-111 | With custom lists off or the master switch off, a watched event must not change any list. |
| REQ-WL-112 | Automatic removal must only touch lists of the user who watched the title. |
| REQ-WL-113 | A completed episode must not remove the item of its show. Only the action that marks the whole show as watched removes a show item. |
| REQ-WL-114 | An event that marks a title as not watched must not restore a removed item. |
| REQ-WL-115 | When the user marks a title as watched and clears its progress in one call, the removal must be in the same transaction as the state change. |

### Prune protection

With `[prune] protect_watchlisted` on, prune keeps titles that are on a custom list of any user. A show item protects the episodes of that show. Upcoming and Watch Next do not protect titles. See [prune](prune.md).

### Feature gates

The router is always mounted, so the OpenAPI document always has the routes. Dependencies check the live settings on each request.

| ID | Requirement |
|---|---|
| REQ-WL-120 | With `[watchlists.native] enabled` off, all routes under `/api/v1/watchlists` must return 503. |
| REQ-WL-121 | With `custom_lists` off, all custom list routes must return 503, and Upcoming must still work. |
| REQ-WL-122 | With `upcoming` off, only the Upcoming route must return 503. |
| REQ-WL-123 | The master switch must also disable Watch Next. |
| REQ-WL-124 | A disabled feature must not delete stored lists. |

## API

All routes need the session of an active, verified user. The router uses `current_active_user` and `require_watchlists_enabled`. The routes have no token scope, so a personal API token gets 403.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/watchlists` | user, `require_custom_lists_enabled` | List the custom lists of the user. |
| POST | `/api/v1/watchlists` | user, `require_custom_lists_enabled` | Create a list. Returns 201. |
| GET | `/api/v1/watchlists/upcoming` | user, `require_upcoming_enabled` | Get upcoming dates. Query: `start`, `end`. |
| GET | `/api/v1/watchlists/{watchlist_id}` | user, owner only, `require_custom_lists_enabled` | Get one list with resolved items. |
| PATCH | `/api/v1/watchlists/{watchlist_id}` | user, owner only, `require_custom_lists_enabled` | Change the name or the description. |
| DELETE | `/api/v1/watchlists/{watchlist_id}` | user, owner only, `require_custom_lists_enabled` | Delete a list. Returns 204. |
| POST | `/api/v1/watchlists/{watchlist_id}/items` | user, owner only, `require_custom_lists_enabled` | Add an item. Returns 201 or 200. Body: `media_kind`, `media_id`. |
| PUT | `/api/v1/watchlists/{watchlist_id}/items/order` | user, owner only, `require_custom_lists_enabled` | Set the order. Body: `item_ids`. |
| DELETE | `/api/v1/watchlists/{watchlist_id}/items/{item_id}` | user, owner only, `require_custom_lists_enabled` | Remove an item. Returns 204. |

| Status | Cause |
|---|---|
| 404 | The list, the item, or the target does not exist, or the user does not own the list. |
| 409 | The user already has a list with this name. |
| 422 | A bad name or description, a limit, a bad order, or a bad date window. |
| 503 | The feature is off. |

An Upcoming item has `media_type`, `id`, `title`, `date`, `air_time`, `poster_id`, `show_id`, `show_name`, `season_number`, `episode_number`, and `downloaded`. The response also has `window_start`, `window_end`, and `truncated`.

## Background tasks

None. All reads compute the current state. Automatic removal runs inside the playback request.

## Configuration

Source: `miramedia/watchlists/config.py`. A superuser can change the keys in System, Settings, Watchlists.

| Key | Default | Effect |
|---|---|---|
| `[watchlists] auto_remove_watched` | `false` | Removes watched items from custom lists. |
| `[watchlists] max_lists_per_user` | `0` | Maximum number of custom lists per user. 0 means no limit. |
| `[watchlists] max_items_per_list` | `0` | Maximum number of items per list. 0 means no limit. |
| `[watchlists.native] enabled` | `true` | Master switch for all watchlist features. |
| `[watchlists.native] custom_lists` | `true` | Turns on custom lists. |
| `[watchlists.native] watch_next` | `true` | Turns on Watch Next. |
| `[watchlists.native] watch_next_include_specials` | `false` | Includes season 0 in Watch Next by default. |
| `[watchlists.native] upcoming` | `true` | Turns on Upcoming. |
| `[watchlists.native] upcoming_default_past_days` | `0` | Days before today in the default window. |
| `[watchlists.native] upcoming_default_future_days` | `30` | Days after today in the default window. |

A lower limit does not delete lists or items that already exist. It only blocks new ones. The old key `watchlists.continue_watching` moves to `[playback]` (`miramedia/settings/normalize.py`). The route `/api/v1/features` returns the flags and the Upcoming defaults to the UI.

## User interface

### `/dashboard/watchlists`

The hub (`web/src/app/(dashboard)/dashboard/watchlists/page.tsx`) shows one card per list with a cover, a description, and an item count.

- Watch Next and Upcoming stay above the custom lists in every sort order. A disabled built-in list has no card.
- The user can search by name and description. Filters are Type (Built-in, Custom) and Items (Empty, Has items).
- The user can sort by name, creation time, update time, and item count. The default is name, A to Z.
- "Add Watchlist" asks for a name, creates the list, and opens it. The toolbar button is hidden when custom lists are off. The empty state "No watchlists yet" shows the button also then.
- The Watch Next count comes from the first 50 rows. The Upcoming count comes from the default window. A cut count is marked as capped.

### `/dashboard/watchlists/[watchlistId]`

The detail page (`web/src/components/watchlists/watchlist-detail.tsx`) shows the items in order.

- Each row links to the movie page or the show page.
- A row with a file has a progress meter. It has a Play or Resume button when streaming is on. It has a download button only when streaming is off and downloads are on.
- A show row plays its next episode. Without one, it shows "All available episodes watched" or "No downloaded episode available".
- Move up and Move down change the order. The UI sends one reorder at a time.
- The row menu always has "Remove from list". It has "Mark watched" and "Mark unwatched" only when the row has a file to play. On a show row, they apply to the next episode.
- A watched item shows the watched date.
- The Settings sheet changes the name and the description. An empty description field clears the description.
- The player stays open when the list reloads or the item leaves the list.
- Removes and reorders show at once and roll back on an error.

### `/dashboard/watchlists/watch-next`

The page (`web/src/components/watchlists/watch-next-detail.tsx`) shows one row per show. It loads 50 rows. "Show more" adds 50 rows, up to 200. After 200, a text tells the user to mark episodes as watched.

### `/dashboard/watchlists/upcoming`

The page (`web/src/app/(dashboard)/dashboard/watchlists/upcoming/page.tsx`) groups items by date.

- The first window uses the server defaults and the date of the browser.
- The presets are Next 7 days, Next 30 days, Next 3 months, Past week + next month, and Past 30 days. The user can also pick a range in a calendar.
- Search covers the title and the show name. Filters are Type and Status (Downloaded, Pending). Both work on the loaded items only.
- The sort is by date, soonest first or latest first.
- A notice says when the server cut the result.

### Other places

| Place | Function |
|---|---|
| Show page and movie page | The "Watchlists" button opens the add dialog (`web/src/components/watchlists/add-to-watchlist.tsx`). The user can pick a list or create one. |
| Episode menu on the show page | "Add to Watchlist" adds one episode. |
| Sidebar | The Watchlists link shows when the master switch is on. |
| Mobile tab bar | Watchlists is the fourth tab when the master switch is on. |
| System, Settings, Watchlists | A superuser edits all keys. |

## Failure handling and invariants

- An item always has one target, one list, and a position that is unique in the list.
- A list never has the same target twice.
- Two parallel adds of the same target give one item. The second call returns the existing item.
- The repository commits inside its own methods. A failure before the commit leaves the list as it was.
- A unique violation rolls back the transaction before the service returns 409.
- Automatic removal after completed playback runs after the progress commit. A failure there keeps the progress and leaves the item on the list.
- Automatic removal does not lock the list and does not change `updated_at`. A reorder that was built from an older read then gets 422.
- The domain calls no external service, so no timeout rule applies.
- When the feature flags cannot load, the Watch Next and Upcoming pages show an error text.

## Security

- Authorization is by ownership in the SQL query, not by a check after the read.
- The 404 for lists of other users prevents a test for valid IDs.
- UUID path parameters and Pydantic bounds reject malformed input before the service runs.
- The bounds of 255, 2000, and 10,000 limit the payload size.
- All SQL uses bound parameters.
- Upcoming shows titles of the whole instance library to every active, verified user. This matches the shared library model.
- Prune reads the lists of all users. Its exclusion reason `watchlisted` shows that some user listed a title. The reason does not name the user or the list.
- The domain stores no secrets.

See [security](../security.md) for the rules that apply to all routes.

## Tests

| Topic | Files |
|---|---|
| Service rules: names, description, limits, order, ownership | `tests/test_watchlists_service.py` |
| Routes, status codes, and response shape | `tests/test_watchlists_router.py` |
| Feature gates | `tests/test_watchlists_feature_flag.py` |
| Automatic removal | `tests/test_watchlists_auto_remove.py` |
| Lock order and rollback on remove | `tests/test_watchlist_remove_lock_order.py` |
| Upcoming window, merge, cap, and queries | `tests/test_upcoming_library.py` |
| Item resolution, position gaps, and list limits under parallel load, with PostgreSQL | `tests/integration/test_watchlists_repository.py` |
| Constraints and cascades, with PostgreSQL | `tests/integration/test_watchlist_models.py` |
| Access by another user, with PostgreSQL | `tests/integration/test_watchlists_ownership.py` |
| Watch Next query, with PostgreSQL | `tests/integration/test_playback_up_next.py` |
| Hub, routes, dialog, detail, and controls | `web/src/components/watchlists/watchlists-hub.test.ts`, `web/src/components/watchlists/watchlists-nav.test.ts`, `web/src/components/watchlists/add-to-watchlist.test.ts`, `web/src/components/watchlists/watchlist-detail.test.ts`, `web/src/components/watchlists/upcoming-controls.test.ts` |
| Player session during list changes | `web/src/components/watchlists/watchlist-playback.test.tsx` |
| Hooks and helpers | `web/src/hooks/use-watchlists.test.ts`, `web/src/lib/watchlists.test.ts`, `web/src/lib/upcoming.test.ts` |
| Browser flows | `web/e2e/watchlists.spec.ts` |

Gaps:

- No test in the files above covers the item limit `max_items_per_list`.
- No test measures the queries on a large library.

## Known gaps

Conflicts between the docs and the code:

- `web/content/docs/user-guide/watchlists.mdx` says that a show appears in Watch Next after the user adds it to a list. The query uses only viewing activity, so a list entry has no effect.
- The same page says that show menus can mark every downloaded episode at once. The component `ShowWatchedMenu` in `web/src/components/watchlists/watched-batch-menu.tsx` exists, but no page uses it. Only the season menu is available. As a result, the UI has no action that removes a show item automatically.
- The authentication docs and the scope text in `miramedia/auth/router.py` say that `library:write` covers watchlists. The watchlist routes reject all API tokens. See [auth](auth.md).

Limits:

- `UpcomingService.fetch_upcoming_items` in `miramedia/upcoming/service.py` treats exactly 100 rows from one source as a cut result. When no more rows exist, it still sets `truncated` and drops the last day, although that day is complete.
- A list with more than 10,000 items cannot be reordered, because `item_ids` accepts at most 10,000 entries. The default limits allow such a list.
- List limits are off by default.
- The list route and the detail route have no pagination.
- Upcoming returns at most 100 items and has no "load more".
- The UI always sends the window dates from the browser. When the browser and the server are in different time zones, "today" can differ.
- The default window from the settings has no upper limit. The 366-day cap applies only when the client sends `start` or `end`. The settings schema also accepts negative day counts.
- The detail page does not check the `custom_lists` flag. A direct link shows a load error when custom lists are off.
- The UI shows a general error text for a duplicate or long name. It does not show the reason from the server.

Technical debt:

- `WatchlistRepository` commits inside its own methods. The position of automatic removal in the playback transaction depends on this.
- `WatchlistService.remove_watched_media_from_lists` in `miramedia/watchlists/service.py` has no caller. `miramedia/watchlists/auto_remove.py` does the same work.
- `filterWatchlistSummaries` in `web/src/components/watchlists/watchlists-hub.ts` is marked as deprecated and stays for old tests.
- The next-episode query exists twice, in `miramedia/watchlists/repository.py` and in `miramedia/playback/repository.py`.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-WL-01 | Smart collections: saved library filters per user | Candidate | Design 313 (local plan) |
| FUT-WL-02 | Private calendar subscriptions for Upcoming | Candidate | Design 320 (local plan) |
| FUT-WL-03 | Move the commit out of the watchlist repository | Candidate | Plan 336 (local plan) |
| FUT-WL-04 | "Load more" on the Upcoming page | Candidate | Plan 343 (local plan) |

### Smart collections (FUT-WL-01)

Intent: a user saves a library filter under a name and opens it again on any device. Example: movies of one genre that the user did not watch. A smart collection stores rules, not members. Custom lists stay the place for a manual choice and order. No code exists.

Proposed behavior:

1. The user sets filters and a sort on the Movies grid or the Shows grid.
2. The user selects "Save as collection" and enters a name.
3. The UI turns the active filters and the sort into a rule document and sends it to the server.
4. A menu lists the collections of the user.
5. When the user opens a collection, the server evaluates the rules and returns a normal library page.

The rule document has these fields:

| Field | Rule |
|---|---|
| `schema_version` | Starts at 1. The server rejects a write with a higher version. The server upgrades an older stored document when it reads it. |
| `media_kind` | `movie` or `show`. One collection has one kind. |
| `match` | Only `all` in the first version. All rules must match. |
| `rules` | 1 to 32 rules. A field can occur once. |
| `sort` | A sort name that the library list accepts. The default is `name-asc`. |
| `default_limit` | Optional. At most 500. |

| Rule field | Kinds | Operators | Values |
|---|---|---|---|
| `library` | both | `in`, `not_in` | 1 to 64 names |
| `genre` | both | `in`, `not_in` | 1 to 64 names |
| `decade` | both | `in`, `not_in` | Integers that divide by 10 |
| `download_status` | movie | `in`, `not_in` | `downloaded`, `not_downloaded` |
| `list_progress` | show | `in`, `not_in` | `none`, `partial`, `complete` |
| `airing` | show | `in`, `not_in` | `ended`, `continuing` |
| `watch_state` | both | `eq` | `watched`, `unwatched` |
| `query` | both | `eq` | One text of at most 200 characters. The design discourages it. |

For a show, `unwatched` means that at least one regular episode that is not skipped is not watched by the user. `watched` means the opposite. The watched rule is the same as for list items. File progress, skipped, and download state are not watch rules.

Storage: a new table `smart_collection` with `id`, `user_id` (cascade on user delete), `name` (1 to 80 characters, unique per user), `media_kind`, `rules_json`, `schema_version`, `position`, `created_at`, and `updated_at`.

Proposed API: `GET` and `POST` on `/collections`, `GET`, `PATCH`, and `DELETE` on `/collections/{id}`, and `GET` on `/collections/{id}/items` with `limit`, `offset`, and `X-Total-Count`.

Constraints:

- Rules are validated data. The server never accepts or stores SQL text.
- Unknown fields, unknown operators, empty value lists, and repeated fields are rejected.
- One rule document is at most 16 KiB. One user has at most 50 collections.
- Only the owner can use a collection. There is no sharing and no superuser access in the first version.
- A rule for a genre or a library that no longer exists matches nothing. It is not an error.
- A rule that the server no longer knows makes the collection stale. The evaluation fails closed, and the UI asks the user to edit the collection.
- The evaluation reuses the library list queries and their pagination.

Not in the first version: OR groups, rules for quality, cast, or rating, collections with both kinds, sharing, and sync to a media server.

Remaining work: the table and migration, the rule schema and validator, the evaluator, the routes, the save action, the collection pages, tests, and documentation.

### Private calendar subscriptions (FUT-WL-02)

Intent: a user adds the Upcoming list to a calendar app on a phone or a computer. Calendar apps poll a URL and cannot log in. The feed therefore needs its own narrow secret. No code exists.

Proposed behavior:

1. The user creates a subscription with a name, for example "Phone", and an optional expiry date.
2. The server returns the full feed URL once. The UI warns that a calendar provider stores this URL and sees the titles.
3. The calendar app polls `/api/v1/calendar/feed/{token}.ics`.
4. The user can see all subscriptions with name, last 4 characters, creation time, last use, and expiry.
5. The user can rotate a subscription, which stops the old URL at once, or delete it.

Storage: a new table `calendar_feed_tokens` with `id`, `user_id` (cascade on user delete), `name` (at most 120 characters), `token_hash` (SHA-256, unique), `preview`, `created_at`, `last_used_at`, `expires_at`, and optionally `revoked_at`.

Proposed management API: `GET` and `POST` on `/users/me/calendar-feed-tokens`, `DELETE` on `/users/me/calendar-feed-tokens/{id}`, and `POST` on `/users/me/calendar-feed-tokens/{id}/rotate`.

Feed content:

| Property | Rule |
|---|---|
| Source | `UpcomingService` with the default window and the cap of 100 items. The feed URL takes no window parameters. |
| Audience | The same titles for every user. The library has no owner per title. |
| Event | One all-day event per item, on the item date. Air times are not used, so no time zone shift can occur. |
| `UID` | `{media_type}-{uuid}@miramedia`. It stays the same between polls. |
| Text | Escaped and folded as RFC 5545 requires. No file paths. |
| Cache | An ETag allows a 304 answer. `Cache-Control` is never public. |

Constraints:

- The secret has the prefix `mmcal_` and works only on the feed route. It never becomes a user session.
- The feed route does not accept personal API tokens.
- The server stores only the hash. It shows the secret once.
- A missing, expired, or deleted secret and an inactive owner all give the same answer, 401 without calendar data.
- Logs must not contain the secret, although it is part of the path.
- The route has a rate limit per token and per address.
- The URL must work behind a reverse proxy with `BASE_PATH`.

The design has four slices: the token table with management routes and an empty feed, the calendar content, the UI, and then rate limits, log redaction, and documentation.

Not planned: public feeds, writes from the calendar app, OAuth to calendar providers, and feeds with a part of the library.

### Smaller items

- FUT-WL-03: the service or the caller commits, not the repository. One transaction can then cover the watched state and the removal in every path.
- FUT-WL-04: Upcoming gets a way to read past the cap of 100 items. Watch Next already has "Show more". Until then, the user picks a shorter window.

### Open questions

- Smart collections: which area owns the code, the library or watchlists? The design works on library lists, and the hub is a natural place for the cards.
- Smart collections: do quality rules, OR groups, and sharing follow after the first version?
- Calendar subscriptions: is the UI in Account settings or on the Upcoming page?
- Is an alias from the former address `/dashboard/calendar` still wanted? An early plan listed it. It does not exist.
- Should an add of a show to a list also put the show in Watch Next, as the user guide says, or should the guide change?
