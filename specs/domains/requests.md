# Requests

| | |
|---|---|
| Status | Shipped, optional. Both backends are off in the code defaults. `config.example.toml` turns the native backend on. |
| Code | `miramedia/requests/`, `web/src/app/(dashboard)/dashboard/requests/`, `web/src/components/request-media-dialog.tsx`, `web/src/components/media-actions-menu.tsx` |
| API prefix | `/api/v1/requests` |
| Baseline | Version 1.2.0 |

## Purpose

Requests let a regular user ask for a movie or a show without control of the library. A superuser approves or rejects each request. A background task adds approved titles to the library, starts the download, and follows the request until a file exists. The domain can also sync requests with Overseerr or Jellyseerr, so that users can keep the tool that they know.

## Scope and ownership

This domain owns:

- The tables `media_request` and `seerr_request_action`.
- The request states and the rules for who can request, read, change, approve, reject, and delete.
- The two request backends in `miramedia/requests/backends/` and the composite of both.
- The sync with Seerr (`miramedia/requests/sync.py`).
- The logic of `fulfill_approved_requests_task`. The function is `fulfill_approved_requests` in `miramedia/scheduler_tasks/media.py`.
- The `[requests]`, `[requests.native]`, and `[requests.seerr]` settings.

This domain does not own:

| Item | Owner |
|---|---|
| The add of a title and the disk check for its files. | [library](library.md) |
| The release search, the scoring, and the download. | [indexers](indexers.md), [downloads](downloads.md) |
| Provider lookup and the choice of a provider. | [metadata](metadata.md) |
| Task lanes, cron schedules, and leadership. | [background jobs](../background-jobs.md) |
| The dependency `require_can_add_media`, which blocks the direct add for regular users. | [auth](auth.md) |
| The inbox and the external providers | [notifications and events](notifications-and-events.md) |
| The settings screen logic and the integration test route. | [configuration](../configuration.md) |

## Concepts

| Term | Meaning |
|---|---|
| Request | One row in `media_request`. It asks for one movie, one whole show, or some seasons of a show. |
| Requester | The user in `requested_by_id`. A request that came from Seerr has no requester. |
| Decider | The superuser in `decided_by_id` who last approved or rejected the request. |
| Fulfillment | The work that adds an approved title and starts its download. |
| Native backend | The local request store and local fulfillment. |
| Seerr | Overseerr or Jellyseerr. Both use the same API. |
| Composite | `CompositeRequestProvider`. It writes to the local store first and then sends the change to Seerr. |
| Mirror | The local copy of a Seerr request. All reads use local rows. |
| Linked request | A request with a `seerr_request_id`. |
| Action | One row in `seerr_request_action`. It is a change that Seerr must receive. |
| Pull | Copy requests from Seerr to local rows. |
| Push | Create local requests in Seerr. |
| Reconcile | One run of replay, pull, and push, in this order. |

## Data model

### `media_request`

Source: `miramedia/requests/models.py` (`MediaRequest`). Migrations: `alembic/versions/3ae9e0afdc49_initial_schema.py` `alembic/versions/t8u9v0w1x2y3_add_seerr_request_id_unique.py`, and `alembic/versions/c54226fbf26d_store_several_seasons_of_a_request.py`.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Request ID. | Primary key. |
| `media_type` | varchar(10) | `movie` or `show`. | Not null. Checked. |
| `title` | varchar | Display title from the client or from Seerr. | Not null. |
| `external_id` | varchar | ID at the metadata provider. | Not null. |
| `imdb_id` | varchar | IMDb ID. The server fills it when it can. | Null allowed. |
| `metadata_provider` | varchar | `native`, `tmdb`, `tvdb`, or empty. | Not null. |
| `movie_id` | UUID | Library movie that the client named or that the fulfillment added. | References `movie.id`, `ON DELETE SET NULL`. |
| `show_id` | UUID | Library show that the client named or that the fulfillment added. | References `show.id`, `ON DELETE SET NULL`. |
| `season_numbers` | JSON list | Requested seasons, in order. An empty list means the whole show. | Not null. Default `[]`. The API refuses seasons for a movie. |
| `status` | varchar(20) | Request state. | Not null. Checked. |
| `wanted_quality` | integer | Preferred quality: 1 is 4K, 2 is 1080p, 3 is 720p, 4 is SD. Null means the default. | The API accepts 1 to 4. |
| `requested_by_id` | UUID | Requester. | References `user.id`, `ON DELETE SET NULL`. |
| `decided_by_id` | UUID | Decider. | References `user.id`, `ON DELETE SET NULL`. |
| `note` | varchar | Free text of the requester. | Null allowed. |
| `source` | varchar(10) | `native` or `seerr`. | Not null. Default `native`. Checked. |
| `tmdb_id` | integer | TMDB ID for Seerr. Cached after the first lookup. | Null allowed. |
| `seerr_request_id` | integer | ID of the linked Seerr request. | Unique. Null for a request without a link. |
| `seerr_media_id` | integer | ID of the Seerr media entry. | Null allowed. |
| `created_at` | timestamptz | Creation time. | Not null. Default `now()`. |
| `updated_at` | timestamptz | Last change. | Not null. Default `now()`. |

The check `media_request_type_matches_fk` forbids `show_id` on a movie request and `movie_id` on a show request. Indexes exist on `status`, on `status` with `media_type`, and on the four foreign keys.

### Request states

| State | Meaning | Usual next states | Who changes it |
|---|---|---|---|
| `pending` | The request waits for a decision. | `approved`, `rejected` | The create sets it for a regular user. A Seerr pull can also set it. |
| `approved` | The request waits for a release. Each fulfillment run searches again. | `downloading`, `rejected` | A superuser, the automatic approval, or a Seerr pull. |
| `downloading` | The title is in the library and has a linked download that is not imported. | `downloaded`, `approved`, `rejected` | The fulfillment task. |
| `downloaded` | At least one file was on disk. | None | The fulfillment task or a Seerr pull. |
| `rejected` | A superuser declined the request. | `approved` | A superuser or a Seerr pull. |

```mermaid
stateDiagram-v2
    [*] --> pending: regular user creates
    [*] --> approved: superuser creates or auto-approve
    pending --> approved: superuser approves
    pending --> rejected: superuser rejects
    rejected --> approved: superuser approves
    approved --> downloading: a download is linked
    approved --> downloaded: file on disk
    downloading --> downloaded: file on disk
    downloading --> approved: the download is gone
    downloading --> rejected: the title was deleted
```

The server does not enforce this order. The approve and reject routes accept a request in any state. Only the UI limits them to pending requests, and it shows the edit only for pending and approved requests. There is no `declined` state in MiraMedia. Seerr uses that word for `rejected`.

### `seerr_request_action`

Source: `miramedia/requests/models.py` (`SeerrRequestAction`). Migration: `alembic/versions/a6b7c8d9e0f1_add_seerr_request_action.py`. The table has no foreign key to `media_request`, so a delete action survives the delete of its request.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Action ID. | Primary key. |
| `local_request_id` | UUID | ID of the local request. | Not null. Indexed. No foreign key. |
| `seerr_request_id` | integer | Target request in Seerr. | Null allowed. Indexed with `sequence`. |
| `seerr_media_id` | integer | Target media in Seerr. | Null allowed. |
| `kind` | varchar(20) | `approve`, `decline`, `delete`, or `mark_available`. | Not null. Checked. |
| `sequence` | integer | Order of the actions of one local request. Starts at 1. | Unique with `local_request_id`. |
| `attempt_count` | integer | Number of claims. | Not null. Default 0. |
| `next_attempt_at` | timestamptz | Earliest time of the next attempt. | Null means now. |
| `claim_token` | UUID | Token of the worker that holds the action. | Null when free. |
| `claim_expires_at` | timestamptz | End of the claim. | Null when free. |
| `http_succeeded_at` | timestamptz | Time of the successful call. | Null before success. |
| `acked_at` | timestamptz | Time when the action was closed. | Null while open. |
| `created_at` | timestamptz | Creation time. | Not null. Default `now()`. |

An action has no state column. Its state follows from the time columns:

| State | Condition | Next | Changed by |
|---|---|---|---|
| Ready | `acked_at` null, no live claim, `next_attempt_at` null or past | Claimed | Replay |
| Claimed | `claim_expires_at` in the future | Closed, waiting, or ready after 120 seconds | Replay |
| Waiting | `next_attempt_at` in the future | Ready | Time |
| Delete sent | `kind` is `delete`, `http_succeeded_at` set, `acked_at` null | Closed | The next pull that does not find the request in Seerr |
| Closed | `acked_at` set | None | Replay or pull |

## Behavior

### Feature gate and direct add

Requests are on when the native backend or Seerr is on. There is no master switch. The router is always mounted so that the OpenAPI document has the routes.

| ID | Requirement |
|---|---|
| REQ-RQ-001 | Requests must be enabled when `[requests.native] enabled` or `[requests.seerr] enabled` is true. |
| REQ-RQ-002 | With requests disabled, every route under `/api/v1/requests` must return 503. |
| REQ-RQ-003 | With requests enabled, a user who is not a superuser must get 403 on the direct add of a title. |
| REQ-RQ-004 | A superuser must be able to add a title directly. |
| REQ-RQ-005 | With requests disabled, the fulfillment task must return without work. |
| REQ-RQ-006 | A Seerr section that is enabled without a URL must not stop the native path. The server logs a warning and runs without Seerr. |

### Permissions

| Operation | Regular user | Superuser |
|---|---|---|
| Create | Yes. The state is `pending`, or `approved` with `auto_approve_users`. | Yes. The state is `approved`. |
| List | Own requests only. | All requests. With `mine=true`, own requests only. |
| Read, update, delete one request | Own requests only. | All requests. |
| Approve, reject | No. | Yes. |
| Read the pending count | Own requests only. | All requests. |

| ID | Requirement |
|---|---|
| REQ-RQ-010 | Any active, verified user with a session must be able to create a request when the feature is on. |
| REQ-RQ-011 | The server must set the requester from the authenticated user. The client cannot choose it. |
| REQ-RQ-012 | A regular user must only get own requests from the list, whatever the value of `mine`. |
| REQ-RQ-013 | A read, update, or delete of a request of another user must return 404 for a regular user. |
| REQ-RQ-014 | Only a superuser must be able to approve or reject. |
| REQ-RQ-015 | Only a superuser must be able to see a request without a requester. Requests that came from Seerr are in this group. |

### Create a request

1. The server decides the automatic approval.
2. When the request has no `imdb_id`, the server releases its database session and looks up the IMDb ID. For the native provider, an external ID that starts with `tt` is the IMDb ID. For other providers, the server loads the metadata in a worker thread.
3. The server checks the open requests of the user (REQ-RQ-109 and REQ-RQ-110) and saves the request.
4. When Seerr is on, the server also creates the request in Seerr. An HTTP failure does not fail the local create.
5. For an approved request, the server queues the fulfillment task.
6. The response is the request with status 201.

| ID | Requirement |
|---|---|
| REQ-RQ-020 | A request by a superuser must start as `approved`. |
| REQ-RQ-021 | A request by a regular user must start as `approved` when `auto_approve_users` is true, and as `pending` otherwise. |
| REQ-RQ-022 | The server must try to fill a missing `imdb_id`. A failed lookup must not fail the create. |
| REQ-RQ-023 | The server must not hold a database transaction open during the lookup or a call to Seerr. |
| REQ-RQ-024 | A create of an approved request must queue `fulfill_approved_requests_task`, as the approve route does. A queue failure must be logged and must not fail the create. |
| REQ-RQ-025 | The server must reject a movie request with a `show_id` and a show request with a `movie_id`. The database check gives 409. |
| REQ-RQ-105 | `title` must have at most 1,000 characters, `note` at most 5,000, and `external_id`, `imdb_id`, and `metadata_provider` at most 255 each. A longer value must give 422. The update route must apply the same limit to `note`, and the note field of the browser must stop at 5,000. |
| REQ-RQ-109 | A user must not get a second open request for the same title. An open request is `pending`, `approved`, or `downloading`. The title is the same when the provider and the external ID, or the IMDb ID, are equal. A request for seasons that the open request does not include must be accepted. The answer must be 409. It must not say that another user has a request for the title. |
| REQ-RQ-110 | `max_open_per_user` must limit the open requests of a regular user. More requests must give 409. The value 0 means no limit. The limit must not apply to a superuser. |
| REQ-RQ-111 | Two creates of one user at the same time must not go past the rules of REQ-RQ-109 and REQ-RQ-110. A lock per user makes them wait. |
| REQ-RQ-112 | `season_numbers` must accept at most 200 numbers from 0 to 9,999. The server must store each number once, in order. Seasons for a movie, or a `wanted_quality` outside 1 to 4, must give 422. |

The server does not look for the title in the library. A request for a title with a file becomes `downloaded` in the next run.

### List and count

| ID | Requirement |
|---|---|
| REQ-RQ-030 | The list must sort by `created_at` and then by `id`, both descending. |
| REQ-RQ-031 | `limit` must accept 1 to 500 with a default of 100. `offset` must be 0 or more with a default of 0. |
| REQ-RQ-032 | The header `X-Total-Count` must contain the number of requests that match the owner, status, and media type filters before pagination. |
| REQ-RQ-033 | The count route must return the number of `pending` requests. A regular user must get the count of own requests only. A superuser must get the count of all users. |

### Update a request

`PUT` accepts only `wanted_quality` and `note`. An omitted field differs from a null field.

| Input | Effect |
|---|---|
| Field omitted | The stored value stays. |
| Field null | The stored value is cleared to null. |
| `note` with an empty string | The empty string is stored. |
| Field with a value | The value replaces the stored value. |

| ID | Requirement |
|---|---|
| REQ-RQ-040 | An omitted `wanted_quality` or `note` must keep the stored value. |
| REQ-RQ-041 | An explicit null must clear `wanted_quality` or `note`. |
| REQ-RQ-042 | The owner and a superuser must be able to update a request in any state. |
| REQ-RQ-043 | An update must not send anything to Seerr. |

### Approve, reject, and delete

| ID | Requirement |
|---|---|
| REQ-RQ-050 | An approve must set `approved` and the decider. |
| REQ-RQ-051 | An approve must queue `fulfill_approved_requests_task`. A queue failure must be logged and must not fail the approve. |
| REQ-RQ-052 | A reject must set `rejected` and the decider. It must not remove a title or stop a download. |
| REQ-RQ-053 | A delete must remove the request row and return 204. It must not remove a title or stop a download. |
| REQ-RQ-054 | An approve, a reject, or a delete of a linked request must save the local change and the Seerr action in one transaction, also while Seerr is off. |
| REQ-RQ-055 | A failed HTTP call to Seerr must not undo the local change. The action stays open for a later replay. |

### Fulfill approved requests

`fulfill_approved_requests_task` runs on the schedule, after each approve, and after a create that is approved automatically. The steps are:

1. Return when requests are disabled, or when another run holds the lock.
2. When Seerr is on, run a reconcile. A failure is logged, and the task continues.
3. Load all requests in `approved` or `downloading`, oldest first.
4. For each request, pick a metadata provider. The provider of the request comes first. Then the `native` provider follows.
5. When the picked provider is native and the external ID is not an IMDb ID, use the stored IMDb ID. When none is stored, look it up and store it. Without an IMDb ID, skip the request and log a warning.
6. For an `approved` request, add the title to the library. An existing title with the same IMDb ID is reused. For a `downloading` request, find the title by the link, by the IMDb ID, or by the external ID. When it is not in the library, set `rejected` and stop.
7. Store the link to the title. When the request has a preferred quality and the title has no quality preference, set the preference of the title.
8. For a `downloading` request, check the disk and the linked download first. When both are gone, continue as for an `approved` request.
9. For an `approved` request, run one automatic download for the title. For a request with seasons, limit the search to these seasons.
10. Check again. When a file exists, set `downloaded`. When a linked download is not imported yet, set `downloading`. In other cases, set `approved`.
11. Load the requests again, and process the ones that arrived during the run.

| ID | Requirement |
|---|---|
| REQ-RQ-060 | One run of the task must process requests one at a time, oldest first. Only one run at a time must work, in all processes. A second run must return at once, and the first run must also process the requests that were approved during the run. |
| REQ-RQ-061 | An exception in one request must be logged and must not stop the other requests. |
| REQ-RQ-062 | After the add step succeeds, a request in `approved` must get one automatic download attempt in each run. It must become `downloading` only when a linked download exists that is not imported yet. When the search finds no release, it must stay `approved`. Without a metadata provider or a usable IMDb ID, or after an error in the add step, it must also stay `approved`. |
| REQ-RQ-063 | For a request that is in `downloading` after the reconcile, the task must run the completion check. It must start no search while the linked download exists. When the download is gone and no file is on disk, the task must search again. It must not add the title again when it was deleted from the library: the request must become `rejected`, and the requester must get the message for a rejection. |
| REQ-RQ-064 | A movie request must become `downloaded` when at least one video file of the movie is on disk. |
| REQ-RQ-065 | A whole-show request must become `downloaded` when at least one episode of any season is on disk. |
| REQ-RQ-066 | The completion check of the task must set a request with seasons to `downloaded` only when at least one episode of these seasons is on disk. A Seerr pull follows its own rules. |
| REQ-RQ-067 | The completion check of the task must not set a request with seasons to `downloaded` when the show has none of these seasons. The request must not become `downloading` without a linked download. |
| REQ-RQ-068 | A request with seasons must search only for episodes of these seasons. |
| REQ-RQ-069 | A request without a usable IMDb ID for the native provider must stay in its state for the next run. |
| REQ-RQ-113 | The fulfillment must store the ID of the title in `movie_id` or `show_id`. |
| REQ-RQ-114 | When the request has a `wanted_quality` and the title has no quality preference, the fulfillment must set the preference of the title to the names of all enabled quality options with that resolution. It must keep a preference that the title has. Without such an option, nothing changes. |

The download follows the rules for automatic downloads. A skipped title, an unreleased title, a title with continuous download off, or a title in backoff gets no search. For a show, the global key `[misc] continuous_download` also applies. The request then stays `approved`. The normal tasks for missing movies and episodes can find a release. See [library](library.md) and [downloads](downloads.md).

The domain adds the whole show, also for a request with seasons. The season limit applies to this first search and to the completion check. The regular task for missing episodes does not know the request and follows its own rules.

### Seerr: write-through

The composite is the provider in the API and in the task. Without a Seerr client, it queues the actions of linked requests and sends nothing.

| Local operation | Sent to Seerr | When |
|---|---|---|
| Create | Create request with TMDB ID, and seasons for a show | At once, when no other worker sends requests. In other cases, and after a failure, the next push sends it while the request is `pending` or `approved`. |
| Approve | Action `approve` | For a linked request |
| Reject | Action `decline` | For a linked request |
| Delete | Action `delete` | For a linked request |
| `downloaded` | Action `mark_available` | For a request with a `seerr_media_id` |
| Update of quality or note | Nothing | Never |

Seerr needs a TMDB ID. The server uses the cached `tmdb_id`, then a numeric external ID of the provider `tmdb`, then a search in Seerr with the IMDb ID. It stores the result. Without a TMDB ID, the request stays local.

| ID | Requirement |
|---|---|
| REQ-RQ-070 | A new local request must be saved before the server calls Seerr. |
| REQ-RQ-071 | A show request with seasons must send these seasons. A whole-show request must send `all`. |
| REQ-RQ-072 | When the answer to a create has a request ID and a media ID, the server must store both directly, before it sends a decision. Without one of them, the request stays without a link and the next push can send it again. |
| REQ-RQ-073 | The link must queue `approve` when the current local state is `approved`, `downloading`, or `downloaded`, and `decline` when it is `rejected`. |
| REQ-RQ-074 | A repeated link with the same IDs must not queue a second open or closed action of the same kind. A link with other IDs must fail for that request only. The local request stays, and the push continues with the next request. |
| REQ-RQ-075 | After a local change that queues an action, the server must at once try to send the first open action of that Seerr request. It must send nothing when that action waits for its next attempt or another worker holds it. |

### Seerr: replay of actions

| ID | Requirement |
|---|---|
| REQ-RQ-080 | A worker must claim an action before it sends the call. The claim must last 120 seconds. |
| REQ-RQ-081 | Two workers must not hold the same action. The claim uses a row lock that skips locked rows. |
| REQ-RQ-082 | An action must wait while an earlier action for the same Seerr request is open. |
| REQ-RQ-083 | The worker must check the claim again before it sends the call. Only the worker with the matching claim token must be able to close or postpone an action. The one exception is a pull, which closes a sent `delete` action without a token. |
| REQ-RQ-084 | A successful `approve`, `decline`, or `mark_available` must close the action. |
| REQ-RQ-085 | A 404 for `mark_available` must close the action. A 404 for `delete` must count as success. |
| REQ-RQ-086 | Any other HTTP error must postpone the action by 30 seconds times the number of attempts, with a maximum of 3,600 seconds. |
| REQ-RQ-087 | A `delete` action must stay open as a tombstone after the successful call, until a pull shows that Seerr no longer has the request. |
| REQ-RQ-088 | The replay step of a reconcile must claim at most 10 actions. The push step must then try at most one action for each new link. |

An open action has no attempt limit. It stays until it succeeds.

### Seerr: pull

A pull reads all Seerr requests in pages of 50. It then updates or creates one local row per Seerr request.

The state of the mirror comes from the first matching row:

| Seerr condition | Local state |
|---|---|
| Media available | `downloaded` |
| Media partly available, for a movie or a show request without seasons | `downloaded` |
| Media partly available, and every requested season available | `downloaded` |
| Request declined | `rejected` |
| Request approved | `approved` |
| Anything else | `pending` |

For a partly available show, the request list can lack the state of a requested season. Then the pull reads the show details from Seerr once per show and pass. When the detail read fails, the season does not count as available.

| ID | Requirement |
|---|---|
| REQ-RQ-090 | A pull must match local rows by `seerr_request_id`. It must not create a second row for the same Seerr request. |
| REQ-RQ-091 | A season must count as available only with the Seerr state "available". Partly available, unknown, or conflicting data must not count. |
| REQ-RQ-092 | A show request with several seasons must become `downloaded` from a pull only when every requested season is available, or when the whole media entry is available. |
| REQ-RQ-093 | A pull must not change the local state while an `approve`, `decline`, or `mark_available` action for that request is open. |
| REQ-RQ-094 | A pull must not create a request again while its `delete` tombstone is open. |
| REQ-RQ-095 | An error in one Seerr request must be logged and must not stop the pull of the others. |
| REQ-RQ-096 | A pull must reuse the title and the IMDb ID of the linked local row, without a title lookup, when both are known and the media type and TMDB ID match. A generated title does not count as known. An IMDb ID in the Seerr request wins over the local one. |
| REQ-RQ-097 | A failed title lookup must keep the known title of the linked local row when its media type and TMDB ID match. In other cases, the title must be `movie` or `tv` and the TMDB ID. |
| REQ-RQ-098 | A pull must store all seasons of a Seerr request in `season_numbers`. For a row with a MiraMedia user, it must keep the stored seasons. |
| REQ-RQ-106 | A pull must not change a `downloading` request to `approved`, and it must not replace the external ID of a `tmdb` or `tvdb` request. |
| REQ-RQ-107 | A pull must not change the state of a `downloaded` request. |
| REQ-RQ-115 | When a linked request without a MiraMedia user is not in the list of Seerr, the pull must ask Seerr for that request. Only a 404 answer must delete the local row, and it must close the open actions of the row. One pull must ask for at most 50 requests. A request of a MiraMedia user must stay. |
| REQ-RQ-116 | The search text `q` must match a part of the title without a difference between capital and small letters. The characters `%` and `_` in it must have no special meaning. `X-Total-Count` must count the matching requests that the user can see. |

A pull keeps the state `downloading` when Seerr reports the request as approved, and it always keeps the state `downloaded`. It keeps `external_id` unless the stored provider is empty or `native`. It also keeps the local `movie_id`, `show_id`, `wanted_quality`, `note`, `requested_by_id`, and `metadata_provider` of an existing row. It overwrites the title, the other IDs, the state, and `source`. A native request that was sent to Seerr therefore gets the source `seerr`.

### Seerr: push and reconcile

A push sends local requests that have the source `native`, no link, and the state `pending` or `approved`.

| ID | Requirement |
|---|---|
| REQ-RQ-100 | A push must skip a request without a TMDB ID and continue with the next one. |
| REQ-RQ-101 | A push must select only requests without a link, and it must read the link again before it sends each request. A push and a create in the API must hold the same lock, in all processes, so that one request is not created two times in Seerr. |
| REQ-RQ-102 | An HTTP error for one request must not stop the push of the others. |
| REQ-RQ-103 | Only one reconcile must run at a time in one process. A lock in the process enforces this. |
| REQ-RQ-104 | A reconcile must replay open actions before the pull, and pull before the push. |
| REQ-RQ-108 | A reconcile must delete the actions that closed more than 30 days ago. |

### Notifications

The user who made a request gets a message in the own inbox after an approval, a rejection, or a completion (`miramedia/requests/notices.py`). A user who decides the own request gets no message. For a request that came from Seerr, a sync that finds a new status sends the message when the row has a MiraMedia user. The domain sends no message on a create. A superuser sees new requests on the dashboard and on the Requests page. The library and download domains send their own notifications for a download. See [notifications and events](notifications-and-events.md).

## API

All routes use `current_active_user` and `require_requests_enabled`. The routes have no token scope, so a personal API token gets 403.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/requests` | user, own requests. superuser, all requests | List requests. Query: `status`, `media_type`, `mine`, `q` (a part of the title, up to 200 characters), `limit`, `offset`. |
| POST | `/api/v1/requests` | user | Create a request. Returns 201. |
| GET | `/api/v1/requests/count` | user | Get the number of pending requests. |
| GET | `/api/v1/requests/{request_id}` | user, owner only. superuser | Get one request. |
| PUT | `/api/v1/requests/{request_id}` | user, owner only. superuser | Change `wanted_quality` or `note`. |
| DELETE | `/api/v1/requests/{request_id}` | user, owner only. superuser | Delete a request. Returns 204. |
| PATCH | `/api/v1/requests/{request_id}/approve` | superuser | Approve and queue the fulfillment. |
| PATCH | `/api/v1/requests/{request_id}/reject` | superuser | Reject. |

The create body has `media_type`, `title`, `external_id`, `imdb_id`, `metadata_provider`, `movie_id`, `show_id`, `season_numbers`, `wanted_quality`, and `note`. The first three are required.

| Status | Cause |
|---|---|
| 403 | A regular user calls approve or reject, or a client uses an API token. |
| 404 | The request does not exist, or the user does not own it. |
| 409 | A second open request for the title, too many open requests, a database constraint, or a link conflict. |
| 422 | Bad input. |
| 503 | Requests are disabled. |

`requested_by_username` in the response is the email address of the requester. The create response can have it as null.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `fulfill_approved_requests_task` | background | `0 */N * * *`, where N is `fulfill_interval_hours`. A value of 0 or less counts as 1. Also after each approve and after a create that is approved automatically. | Reconcile with Seerr, add approved titles, start downloads, and detect completion. | The add reuses an existing title. The state decides between search and check. Actions have claims and an order. The link is stored directly after the create. |

A crash between the search and the state change leaves the request in `approved`, so the next run searches again. See [background jobs](../background-jobs.md) for the runtime.

## Configuration

Source: `miramedia/requests/config.py`. A superuser can change the keys in System, Settings, Requests.

| Key | Code default | Value in `config.example.toml` | Effect |
|---|---|---|---|
| `[requests] auto_approve_users` | `false` | `false` | Approves requests of regular users automatically. |
| `[requests] fulfill_interval_hours` | `2` | `2` | Hours between two scheduled runs. |
| `[requests] max_open_per_user` | `100` | `100` | Open requests that a regular user can have. 0 means no limit. |
| `[requests.native] enabled` | `false` | `true` | Turns on the native backend. The fulfillment runs when either backend is on. |
| `[requests.seerr] enabled` | `false` | `false` | Turns on the sync with Seerr. |
| `[requests.seerr] url` | empty | empty | Base URL of Seerr. The client adds `/api/v1`. |
| `[requests.seerr] api_key` | empty | empty | API key for the header `X-Api-Key`. It is a secret. |

Old keys (`miramedia/settings/normalize.py`):

- `requests.enabled = true` becomes `[requests.native] enabled = true`, unless that key exists.
- `requests.auto_approve_superuser` is dropped. Superusers always get the automatic approval.

The Test button for Seerr calls the settings route `/api/v1/system/settings/integrations/{integration}/test` with `seerr`. It reads the Seerr status and shows the version.

## User interface

### `/dashboard/requests`

The page (`web/src/app/(dashboard)/dashboard/requests/page.tsx`) lists requests. A regular user sees own requests. A superuser sees all.

- Columns are Title, Type, Quality, Requested by, Created, Note, and Status.
- Status and Type filters apply to the full list on the server.
- The search covers the titles of all pages on the server. The status, type, search, and page are in the URL.
- The Quality filter, the sort, and the grouping apply to the loaded page only. The labels say so.
- The page size is 100. The user can choose 20, 50, 100, or 200.
- The default group is Status, in the order Pending, Approved, Downloading, Downloaded, Rejected.
- A superuser gets Approve and Reject on a pending row. The bulk bar has Approve, Reject, and Delete. Bulk approve and bulk reject skip requests that are not pending.
- The menu of a row has Edit for a pending or approved request, and Delete. Edit changes the quality and the note. A regular user has this menu for own requests, and Delete in the bulk bar.
- The title of a request with seasons shows the season numbers.
- A failed load shows an error with Retry.

### Request dialog

`web/src/components/request-media-dialog.tsx` opens from the card on the add pages and in the dashboard recommendations (`web/src/components/add-media-card.tsx`).

- The Request button shows when requests are on, the user is not a superuser, and the title is not in the library.
- The user selects a quality (Default, 4K, 1080p, 720p, SD) and can enter a note.
- For a show, the user can enter seasons, for example `1, 3-5`. An empty field means all seasons. A wrong text disables the submit button.
- After a failure, the dialog stays open, keeps the input, and shows the reason of the server.

The detail page of a library title (`web/src/components/media-actions-menu.tsx`) uses the same dialog. It shows for a user who is not a superuser when requests are on, and it sends the `movie_id` or `show_id` of the title.

### Other places

| Place | Function |
|---|---|
| Sidebar | The Requests link shows for every user when requests are on. |
| Dashboard | A card shows the number of pending requests. A regular user sees only the count of own requests. |
| System, Settings, Requests | A superuser edits the keys and tests the Seerr connection. |

## Failure handling and invariants

- The local database is the only source for reads. A Seerr outage never blocks a read or a local change.
- A local change to a linked request and its action are one transaction.
- Actions for one request keep their order through `sequence` and an advisory lock per Seerr request.
- A worker that crashes after a claim loses the claim after 120 seconds. Another worker then sends the action again. Seerr can get the same call twice.
- A failed pull changes nothing and is logged. The task continues with the local requests.
- The Seerr client has a timeout of 15 seconds per call.
- The code closes the Seerr client after each API request and each task step.
- The request code releases the database session before each call to a metadata provider or to Seerr.
- A deleted user leaves requests without a requester. Regular users can no longer see them.
- A deleted library title clears `movie_id` or `show_id`. The next run sets a `downloading` request to `rejected`. An `approved` request stays approved, and the next run adds the title again. Reject the request to prevent this.
- A deleted file does not change a `downloaded` request.

## Security

- The router enforces the login. `_authorize_owner` enforces the ownership. `SuperuserDep` protects approve and reject.
- The 404 for foreign requests prevents a test for valid IDs.
- While requests are enabled, a regular user gets 403 from the direct add routes (`require_can_add_media`).
- The Seerr API key is a secret setting. The settings API masks it. See [configuration](../configuration.md).
- Only a superuser can set the Seerr URL.
- The UI shows `title` and `note` as text.

See [security](../security.md) for the rules that apply to all routes.

## Tests

| Topic | Files |
|---|---|
| List access per role | `tests/test_requests_router_auth.py` |
| Pagination, order, and total | `tests/test_requests_pagination.py` |
| Update fields and clear rules | `tests/test_request_update_fields.py` |
| IMDb ID lookup and session release | `tests/test_requests_imdb_resolution.py` |
| Fulfillment task | `tests/test_fulfill_requests_task.py` |
| Season scope of search and completion | `tests/test_request_season_scope.py` |
| Composite write-through | `tests/test_composite_request_provider.py` |
| State mapping, season availability, pull, and push | `tests/test_seerr_sync.py` |
| Metadata reuse in a pull | `tests/test_seerr_metadata_reuse.py` |
| Claims, order, retries, tombstones, and links | `tests/test_seerr_action_replay.py` |
| Action table and migration | `tests/test_seerr_action_migration.py` |
| Retry delay, purge, state rules, duplicates, the limit per user, and one create in Seerr on PostgreSQL | `tests/integration/test_seerr_actions.py` |
| Dialog and page after transport failures | `web/src/components/request-transport-recovery.test.tsx` |

Gaps:

- The route tests cover only the list. No route test covers the 404 for requests of other users, the superuser rule for approve and reject, the 503 gate, or the block of the direct add.
- No PostgreSQL integration test covers two workers that claim an action at the same time.

## Known gaps

Limits:

- One episode is enough to mark a show request or a request with seasons as `downloaded`. The rest can still be missing. The owner kept this rule on purpose.
- The server does not tell a user that the title of a request is in the library already. The add pages show View for such a title.
- The preferred quality applies to the whole title. A later request for the same title does not change it.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-RQ-01 | Discovery and request hub | Candidate | Design 312 (local plan) |

### Discovery and request hub (FUT-RQ-01)

Intent: a user finds, requests, or adds a title on one page. Today discovery is split between two add pages and the dashboard rows, and the add pages look like administration pages. No code exists.

Proposed behavior:

1. The page has the address `/dashboard/discover`. The query parameter `tab` selects `shows` or `movies`, with `shows` as the default. The parameter `q` fills the search field.
2. The page has two tabs and one search field. One tab shows one media type.
3. Without a search, the page shows the first page of recommended titles.
4. With a search, the page shows the result list of the search route. Suggestions start at 2 characters.
5. Each result uses the existing card. A title in the library gets View. A superuser gets Add. A regular user gets Request when requests are on.
6. The sidebar gets a Discover item for all users. The "More recommendations" link on the dashboard opens the hub with the matching tab.
7. The page has loading, empty, and error states. The error state has Retry.

Constraints:

- The first slice changes only the frontend. It uses the existing search and recommended routes for shows and movies. See [metadata](metadata.md).
- The server stays the authority for permissions. The hub must not weaken `require_can_add_media` or the ownership rules of requests.
- The first slice shows only the first page of recommendations. Endless scrolling needs providers that return different pages for a rising `skip`. The design found that the providers do not guarantee this.
- The Requests page stays the inbox for decisions. The hub does not replace it.
- The add pages stay.
- The hub works on a phone with one column and no horizontal overflow.

Not planned: personal recommendations, a combined backend route, and special discovery for Seerr.

Acceptance: a regular user can open a card, submit a request, and never sends a direct add. A superuser can add from the same page. After an add, the card shows View.

Remaining work: the page, the sidebar item, the changed link, browser tests, and documentation.

### Open questions

- Hub: do the add pages stay under their names, or do they become aliases of the hub?
- Hub: does the page open with Shows, or with the tab that the user used last?
- Hub: does the sidebar hide the add button from users who can only request?
- Hub: is a search over movies and shows together useful, and how does it merge results?
- Hub: when do the providers get a reliable way to page through recommendations?
- Does a show request need a stricter rule than one episode before it becomes `downloaded`?
