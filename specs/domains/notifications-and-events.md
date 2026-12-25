# Notifications and events

| | |
|---|---|
| Status | Partial. The inbox, four external providers, delivery health, and live events ship. The outbound webhook client has no provider and no caller. |
| Code | `miramedia/notifications/`, `miramedia/events/`, `web/src/app/(dashboard)/dashboard/notifications/`, `web/src/hooks/use-event-stream.ts` |
| API prefix | `/api/v1/notifications`, `/api/v1/events` |
| Baseline | Version 1.2.0 |

## Purpose

Notifications tell people about work that MiraMedia did without them, for example an import or an automatic download. A notification can go to the in-app inbox and to external providers.

Events tell open browser pages that data changed. A page receives a small message and then reads the new data from the REST API. Events replace fast polling on the torrents, imports, and encodes pages.

The two parts are separate. A notification does not publish an event, and an event does not create a notification.

## Scope and ownership

This domain owns:

- The `notification` table, its routes, and the inbox page.
- The external providers, the provider snapshot, duplicate suppression, and the `notification_delivery_health` table.
- The outbound webhook client, the envelope signature, and the webhook destination policy.
- The event bus, the PostgreSQL bridge between processes, and the event stream route.

This domain does not own:

- The decision to send a notification. The caller domain owns it. See [imports](imports.md), [downloads](downloads.md), [library](library.md), [metadata](metadata.md), [prune](prune.md), and [system](system.md).
- The delivery health report and the Status page that shows it. See [system](system.md).
- The Settings form, the integration test buttons, and the settings revision. See [configuration](../configuration.md).
- The password reset email. It uses the same `[notifications.smtp_config]` section and the same `send_email` function. See [auth](auth.md).
- The schedule of the cleanup task. See [background jobs](../background-jobs.md).
- The search stream at `/api/v1/torrents/search/stream` and the indexer test stream. They are separate server-sent event responses. See [downloads](downloads.md) and [indexers](indexers.md).

## Concepts

| Term | Meaning |
|---|---|
| Inbox | The list of rows in the `notification` table. |
| Native notifications | The inbox feature. `[notifications.native] enabled` controls it. |
| External provider | An adapter that sends a message to email, Gotify, ntfy, or Pushover. |
| Provider snapshot | An immutable list of built providers with the settings revision that built them (`ProviderBuildCapture`). |
| Inbox and external path | A caller uses `NotificationService.send_notification_to_all_providers`. The message goes to the external providers and to the inbox. |
| External-only path | A caller uses `notification_manager.send_notification`. The message goes to the external providers only. |
| Suppression | The manager drops a message with the same title and body inside the suppression window. |
| Delivery observation | One result of one provider call, or one suppression. |
| Mailbox | The in-memory store that holds the newest observation for each health ID until it is written. |
| Event | A type name and a small data object. |
| Event bus | The hub in one process that copies each event to each subscriber (`EventBus`). |
| Event bridge | The PostgreSQL `LISTEN` and `NOTIFY` connection that copies events between processes. |

## Data model

### `notification`

Model: `miramedia/notifications/models.py` (`Notification`).

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `id` | UUID | Notification ID. The application creates it. | Primary key |
| `message` | Text | The title and the body in one string: `<title>: <message>` | Not null |
| `read` | Boolean | The read flag | Not null |
| `timestamp` | Timestamp with time zone | Creation time in UTC. The application sets it. | Not null |

Indexes: `ix_notification_timestamp` on `timestamp DESC`, and `ix_notification_unread` on `timestamp` for rows where `read = false`.

The table has no category, no link, and no severity.

| State | Meaning | Next states | Changed by |
|---|---|---|---|
| Unread (`read = false`) | The start state | Read, deleted | An inbox route |
| Read (`read = true`) | A user marked it as read | Unread, deleted | An inbox route, or the cleanup task when the row is old |

### `notification_delivery_health`

Model: `miramedia/notifications/delivery_health.py` (`NotificationDeliveryHealth`). The table holds at most five rows. It holds the last result only. It holds no title, no message, no recipient, no URL, and no error text.

| Column | Type | Meaning | Constraints |
|---|---|---|---|
| `provider_id` | Text | `email`, `gotify`, `ntfy`, `pushover`, or `suppression` | Primary key |
| `outcome` | Text | `success`, `failure`, or `suppressed` | Provider rows accept `success` and `failure`. The `suppression` row accepts only `suppressed`. |
| `error_class` | Text | The exception class name, or `ProviderReturnedFalse` | Set only for `failure`. It must match `^[A-Za-z_][A-Za-z0-9_]{0,127}$`. |
| `attempt_revision` | Integer | The settings revision of the provider snapshot that made the attempt | 0 or more |
| `generation` | Big integer | The write count. The database adds 1 on each update. | 1 or more |
| `observed_at` | Timestamp with time zone | The database clock at the write | Not null. Default `clock_timestamp()`. |

| Outcome | Meaning | Next outcomes | Changed by |
|---|---|---|---|
| `success` | The adapter returned true | `success`, `failure` | The drain task in the process that sent the message |
| `failure` | The adapter raised an error or returned false | `success`, `failure` | The same |
| `suppressed` | The manager dropped a duplicate | `suppressed` | The same |

The stored outcome is not the same as the state on the Status page. The [system](system.md) spec gives the rules for `success`, `failure`, `stale`, and `unknown` in the report.

## Behavior

### Which work sends a notification

| Title | Cause | Inbox row | Source |
|---|---|---|---|
| `TV Show imported successfully` | Every linked episode file of a torrent imported | Yes | `miramedia/shows/service.py` |
| `Failed to import TV Show` | At least one linked episode file did not import | Yes | `miramedia/shows/service.py` |
| `Missing Episode File` | No video in the torrent matches an episode | Yes | `miramedia/shows/service.py` |
| `Source Files Missing` | The torrent has no video on disk | Yes | `miramedia/shows/service.py`, `miramedia/movies/service.py` |
| `Movie Downloaded` | Every linked movie file of a torrent imported | Yes | `miramedia/movies/service.py` |
| `Import Failed` | A movie file did not import | Yes | `miramedia/movies/service.py` |
| `Manual Import Required` | No suitable video exists, or the second largest video is at least 80% of the largest | Yes | `miramedia/movies/service.py` |
| `Auto-download started` | The automatic sweep started a season pack, an episode, or a movie | Yes | `miramedia/media_service.py` |
| `Quality upgrade started` | The sweep started a better release of a movie | Yes | `miramedia/media_service.py` |
| `Library prune` | A prune run selected at least one title and `[prune] notify` is true | Yes | `miramedia/prune/service.py` |
| `Download removed by screening` | Payload screening removed a download and blocked its hash | No | `miramedia/torrents/screening.py` |
| `TMDB API Error` | A TMDB request failed | No | `miramedia/metadata/backends/tmdb.py` |
| `Could not add show`, `Could not add movie` | A background add failed. A title that already exists is not a failure. | No | `miramedia/scheduler_tasks/media.py` (`notify_add_failure`) |
| `MiraMedia update available` | The update check found a newer release and `[updates] notify_on_new_version` is true | No | `miramedia/scheduler_tasks/media.py` (`notify_update_available`) |

No other domain sends a notification. A media request does not send one when it is created, approved, rejected, or fulfilled.

### Send to the inbox and to the providers

1. The caller calls `NotificationService.send_notification_to_all_providers(title, message)`.
2. The service calls `release_session_before_external_io`. This commits open work and returns the database connection to the pool.
3. The service runs the manager in a worker thread and waits for it.
4. When native notifications are on, the service writes one `notification` row and commits. The message is `<title>: <message>` with no subject prefix.

The inbox write happens after the provider calls. A slow provider delays the inbox row and the caller. Duplicate suppression does not apply to the inbox.

| ID | Requirement |
|---|---|
| REQ-NOTIF-001 | The service must release the database session before it calls the external providers. |
| REQ-NOTIF-002 | The service must run the provider calls in a worker thread, not on the event loop. |
| REQ-NOTIF-003 | The service must write one inbox row for each call when `[notifications.native] enabled` is true. |
| REQ-NOTIF-004 | The service must not write an inbox row when `[notifications.native] enabled` is false. The external providers must still run. |
| REQ-NOTIF-005 | A new inbox row must be unread and must have a UTC timestamp. |
| REQ-NOTIF-006 | An inbox row must not contain the subject prefix. |
| REQ-NOTIF-007 | A provider failure must not stop the inbox write. |

### Build and publish the provider snapshot

A provider object keeps the config section that it had when it was built. For this reason a settings change publishes a new snapshot. It does not change the old one.

1. Startup publishes a snapshot with revision 0 from the file config, before the database starts.
2. The settings runtime publishes a second snapshot after it applies the database overrides. This snapshot has the committed revision.
3. A settings change publishes a new snapshot after the live config applies. A rollback publishes a snapshot for the restored revision.
4. Another process publishes its own snapshot when it receives `settings.revision.changed`, or when its 30-second reconcile finds a newer revision.
5. A send with no snapshot builds one first, so that a short-lived process does not skip enabled providers.

| ID | Requirement |
|---|---|
| REQ-NOTIF-010 | A send must read the provider list and its settings revision together from one snapshot. |
| REQ-NOTIF-011 | The builder must check the providers in this order: email, Gotify, ntfy, Pushover. |
| REQ-NOTIF-012 | The snapshot must contain only providers whose `enabled` key is true. |
| REQ-NOTIF-013 | A constructor error in one provider must be logged and must not remove the other providers. |
| REQ-NOTIF-014 | An error outside the constructors must keep the previous snapshot. |
| REQ-NOTIF-015 | A settings change must take effect for new sends without a restart. |

### Send to the external providers

The entry point is `miramedia/notifications/manager.py` (`NotificationManager.send_notification`).

1. Read the provider snapshot. Stop when it has no providers.
2. Compare the pair of title and body with the recent sends of this process. When the last attempt to send the same pair started less than 900 seconds ago, count it, record `suppressed`, and stop. A failed attempt also starts the window.
3. Add the subject prefix to the title when it is not empty. The manager removes outer spaces from the prefix and puts one space between the prefix and the title.
4. When the manager holds a count of suppressed copies, add ` (+N similar suppressed in the last M min)` to the body.
5. Call each provider in order. One failure does not stop the next provider.
6. Record one observation for each provider call.

There is no retry for the four providers, no queue, and no delivery history. A failed message is lost for that provider.

| ID | Requirement |
|---|---|
| REQ-NOTIF-020 | The manager must do nothing when no provider is enabled. It must not record a suppression in this case. |
| REQ-NOTIF-021 | The manager must suppress a second message with an equal title and an equal body inside the window. The default window is 900 seconds. |
| REQ-NOTIF-022 | Two messages with the same title and different bodies must both be sent. |
| REQ-NOTIF-023 | The first send after the window must report the number of suppressed copies in the body. The number is lost when the manager removed the expired entry first (REQ-NOTIF-024). |
| REQ-NOTIF-024 | The manager must remove expired suppression entries when it holds more than 256 entries. |
| REQ-NOTIF-025 | When a provider raises an exception, the log record of the manager must contain the provider class and the exception class only. |
| REQ-NOTIF-026 | An exception must be recorded as `failure` with a safe class name. A false result must be recorded as `failure` with `ProviderReturnedFalse`. |
| REQ-NOTIF-027 | An error in the health record must not stop the send. |
| REQ-NOTIF-028 | The manager must read the subject prefix from the live config on each send. |

### Provider formats

The HTTP adapters do not follow redirects. They treat a response status of 200 to 299 as success, and any other status as failure. Each HTTP request has a timeout of 60 seconds.

| Provider | Request | Title | Body |
|---|---|---|---|
| Email | SMTP to `smtp_host:smtp_port` with a 60-second timeout. TLS as in REQ-NOTIF-032. One connection and one message for each recipient. | `MiraMedia - <title>`. Line breaks become spaces. | HTML. The adapter escapes the message. |
| Gotify | `POST <url>/message` with the header `X-Gotify-Key` | `<title>` in JSON | `message` in JSON |
| ntfy | `POST <url>` | Header `Title: MiraMedia - <title>`. The adapter removes control characters. | UTF-8 text |
| Pushover | `POST https://api.pushover.net/1/messages.json` with form fields `token` and `user` | `MiraMedia - <title>`. The adapter removes control characters. | `message` form field |

| ID | Requirement |
|---|---|
| REQ-NOTIF-030 | The email adapter must try every recipient. It must return false when at least one recipient fails. |
| REQ-NOTIF-031 | The email adapter must escape HTML in the message. |
| REQ-NOTIF-032 | When `use_tls` is true, the SMTP client must use implicit TLS on port 465 and `STARTTLS` on each other port, before it logs in. It must log in for every message. |
| REQ-NOTIF-033 | The email, ntfy, and Pushover adapters must keep line breaks out of the title. |
| REQ-NOTIF-034 | An HTTP adapter must not follow a redirect and must return false when the response status is outside 200 to 299. The URL must therefore be the final address. |
| REQ-NOTIF-035 | The log record of a sent email must give the subject and must not contain the address of the recipient. |
| REQ-NOTIF-036 | With `use_tls`, the SMTP client must check the certificate and the host name of the mail server, unless `allow_self_signed` is true. A failed check must stop the send before the login. |
| REQ-NOTIF-037 | Notification emails, password reset emails, and the `smtp` connection test must use the same connection function (`open_smtp` in `miramedia/notifications/utils.py`). |
| REQ-NOTIF-114 | The Gotify adapter must accept a URL with or without a slash at the end. |
| REQ-NOTIF-115 | The message for a failed background add must give a general reason. The full error must stay in the server log. |

### Record delivery health

The mailbox keeps one slot for each health ID. A new observation replaces the old one in its slot. One drain task writes the slots in one upsert.

```mermaid
stateDiagram-v2
    [*] --> Open: application startup
    Open --> Draining: an observation arrives
    Draining --> Draining: a newer observation arrived during the write
    Draining --> Open: no newer observation
    Open --> Closed: application shutdown
    Draining --> Closed: shutdown, wait up to 5 seconds, then cancel
    Closed --> [*]
```

| ID | Requirement |
|---|---|
| REQ-NOTIF-040 | A provider thread must publish an observation without a wait for the database. |
| REQ-NOTIF-041 | A burst must cause at most one scheduled wakeup and one drain task. Only the newest observation of each ID is kept. |
| REQ-NOTIF-042 | The drain must write its batch with one ordered upsert in its own background session. |
| REQ-NOTIF-043 | The database must assign `observed_at`. The first write of a row must set `generation` to 1, and the database must add 1 on each later write. |
| REQ-NOTIF-044 | A failed write must drop its batch, log the exception class, and continue with newer observations. It must not send the notification again. |
| REQ-NOTIF-045 | An observation with no open mailbox must be dropped without an error. |
| REQ-NOTIF-046 | Shutdown must close publication, wait up to 5 seconds for the drain, then cancel it and wait for the session cleanup. The close must drop observations that no drain has taken yet. The full step has a limit of 10 seconds. After this limit, shutdown continues without the cleanup. |
| REQ-NOTIF-047 | A caller cancellation during shutdown must be raised again after the cleanup completes, or after the shutdown step reaches its limit of 10 seconds. |

The API process and the dedicated scheduler process each open one mailbox. Both write the same rows, so the last write wins.

### Read and change the inbox

| ID | Requirement |
|---|---|
| REQ-NOTIF-050 | The list routes must return at most 100 rows, newest first. The routes have no page parameter and no total. |
| REQ-NOTIF-051 | A read, unread, or delete request for an unknown ID must return 404. |
| REQ-NOTIF-052 | A read or unread request for a row that already has that state must succeed with 204. |
| REQ-NOTIF-053 | Every inbox route must require an active and verified user. |
| REQ-NOTIF-055 | The inbox routes must accept only a superuser. The inbox is shared, and its messages name the activity of all users. |
| REQ-NOTIF-054 | The inbox routes must work when native notifications are off. The flag hides the page, stops new rows, and stops the cleanup task. |

### Clean up the inbox

`cleanup_old_notifications_task` runs each day at 03:00.

| ID | Requirement |
|---|---|
| REQ-NOTIF-060 | The task must delete rows that are read and older than `[notifications.native] retention_days`. A value of 0 or less must keep all rows. |
| REQ-NOTIF-061 | The task must not delete an unread row, at any age. |
| REQ-NOTIF-062 | The task must do nothing when native notifications are off. |

### Outbound webhook client

`miramedia/notifications/webhook_client.py` (`deliver_webhook`) is complete and has tests. No code in `miramedia/` calls it. No provider, config section, or settings form exists. One helper has a second use: the Jellyfin client of [viewing sync](viewing-sync.md) calls `validate_webhook_url`.

The client sends this body:

```json
{
  "version": 1,
  "id": "<uuid>",
  "type": "notification.message",
  "time": "2026-12-24T10:15:30.123Z",
  "source": "miramedia",
  "data": { "title": "<title>", "message": "<message>" }
}
```

With a signing secret, the request has three more headers: `X-MiraMedia-Webhook-Id`, `X-MiraMedia-Webhook-Timestamp`, and `X-MiraMedia-Webhook-Signature`. The signature is `v1=` and the hexadecimal HMAC-SHA256 of `{id}.{timestamp}.{body}`.

| ID | Requirement |
|---|---|
| REQ-NOTIF-070 | The client must accept only `https` URLs unless `allow_insecure_transport` is true. |
| REQ-NOTIF-071 | The client must reject a URL that contains a user name or a password. |
| REQ-NOTIF-072 | The client must check every resolved address. Unspecified, multicast, and link-local addresses must always be denied. |
| REQ-NOTIF-073 | Loopback, private, site-local, and carrier-grade NAT addresses must be denied unless `allow_private_network` is true. An IPv6 address that contains an IPv4 address must follow the rule of that IPv4 address. |
| REQ-NOTIF-074 | The client must connect to the address that it checked and must verify TLS for the original host name. It must refuse a request without a checked address for its host. |
| REQ-NOTIF-075 | The client must follow at most 3 redirects in each attempt. It must follow only status 307 and 308, and only to the same scheme, host, and port. |
| REQ-NOTIF-076 | The client must make at most 3 attempts, with a pause of 1 second and then 2 seconds. |
| REQ-NOTIF-077 | The client must retry transport errors, status 408, status 429, and status 500 or higher. Other failures must be final. Exception: a transport error during the read of the response body is not retried. It goes to the caller as an exception. |
| REQ-NOTIF-078 | Every attempt must use the same envelope ID and body. With a signing secret, every attempt must also have a new timestamp and a new signature. |
| REQ-NOTIF-079 | The client must stop the read of a response when the body is more than 65,536 bytes, use a 10-second timeout, and ignore proxy environment variables. |

### Publish events

A caller calls `get_event_bus().publish(Event(type, data))`. The call does not wait. It is safe from any thread.

| Event type | Data | Published when | Source |
|---|---|---|---|
| `torrent.created` | `id` | A torrent row is inserted | `miramedia/torrents/service.py` |
| `torrent.updated` | `id` | A live status is saved, or a user pauses or resumes a torrent | `miramedia/torrents/service.py` |
| `torrent.deleted` | `id` | A torrent row is deleted, or screening removes a torrent | `miramedia/torrents/service.py`, `miramedia/torrents/screening.py` |
| `torrent.screened` | `id`, `title`, `hash`, `reason` | Payload screening removes a download | `miramedia/torrents/screening.py` |
| `torrent.refresh` | None | An import sweep ends, or the import queue table changes | `miramedia/scheduler_tasks/media.py`, `miramedia/imports/queue/sync.py` |
| `import.updated` | `torrent_id` | The import status of a torrent is reset for a retry | `miramedia/torrents/service.py` |
| `encode.updated` | `job_id`, or `queue_id` with the value `current` | An encode job or the encode queue changes | `miramedia/encode/service.py` |
| `settings.revision.changed` | `revision` | A settings change commits | `miramedia/settings/reload.py` |

The stream route adds one event of its own, `ready`, with the data `{}`.

| ID | Requirement |
|---|---|
| REQ-NOTIF-080 | Each subscriber must have its own queue of 256 events. |
| REQ-NOTIF-081 | When a queue is full, the bus must drop the new event for that subscriber and must not block the publisher. |
| REQ-NOTIF-082 | A publish from a worker thread must deliver on the event loop of the subscribers. |
| REQ-NOTIF-083 | A publisher must keep the event data small. A client must read the full data from the REST API. The bus does not check the size. Only the bridge has a limit (REQ-NOTIF-092). |

### Copy events between processes

The bridge uses the PostgreSQL channel `miramedia_events`. Startup starts it in the API process and in the dedicated scheduler process. When the start fails, the process logs the error and continues with local events only.

| ID | Requirement |
|---|---|
| REQ-NOTIF-090 | Each process must ignore bridge messages that it sent. |
| REQ-NOTIF-091 | The outbound queue must hold at most 1,024 events. A new event must be dropped when the queue is full. |
| REQ-NOTIF-092 | A payload over 7,000 bytes must be sent with an empty data object. |
| REQ-NOTIF-093 | After an error the bridge must wait 5 seconds and connect again. After a closed connection with no error it must connect again without this pause. |
| REQ-NOTIF-094 | The bridge must keep one event that it took from the queue and must send it on the next connection. A duplicate event is possible. |
| REQ-NOTIF-095 | `MIRAMEDIA_EVENT_BRIDGE_DISABLED=true` must stop the bridge from starting. |

PostgreSQL does not store events for a process that is not connected. The settings runtime covers this limit with its 30-second reconcile. The browser pages cover it with slow polling.

### Stream events to a browser

1. The route checks that the user is active and verified.
2. The route calls `release_session_before_external_io` before it sends the first byte.
3. The stream subscribes to the bus.
4. The stream sends `ready`, and then each event with its type name and JSON data.
5. The stream sends a ping comment every 15 seconds.
6. On disconnect, or after 5 minutes, the stream removes the subscriber and ends.

| ID | Requirement |
|---|---|
| REQ-NOTIF-100 | `/api/v1/events/stream` must reject an anonymous user with 401 and an unverified user with 403. |
| REQ-NOTIF-101 | The route must not hold a database connection while it streams. |
| REQ-NOTIF-102 | The stream must send a keepalive comment every 15 seconds. |
| REQ-NOTIF-103 | A disconnect must remove the subscriber, also when no event arrives. A request that ends before the stream starts must leave no subscriber. |
| REQ-NOTIF-116 | The stream must end after 5 minutes. The browser connects again, and the route then checks the login of the user again. |

The stream has no event IDs and no replay.

### Reconnect in the browser

`web/src/hooks/use-event-stream.ts` (`useEventStream`) is the client for this stream. It closes the `EventSource` on any error and opens a new one after 1, 2, 4, 8, and then 16 seconds. A successful open sets the delay to 1 second again.

`web/src/lib/managed-event-source.ts` (`createManagedEventSource`) is a different client. The search dialog and the indexer site test use it for streams that end. It lets the browser reconnect, reports a terminal outcome one time, and can limit the error state with a timer. The search dialog uses a limit of 10 seconds.

| ID | Requirement |
|---|---|
| REQ-NOTIF-110 | The client must send cookies with the stream request. |
| REQ-NOTIF-111 | The client must reconnect with a delay that starts at 1 second, doubles, and stops at 16 seconds. |
| REQ-NOTIF-112 | An unmount must close the stream and cancel a planned reconnect. |
| REQ-NOTIF-113 | The torrents page must join `torrent.updated` and `import.updated` events into one list refresh each 250 milliseconds. |
| REQ-NOTIF-117 | After a reconnect the client must refresh the imports list and the torrent lists one time, when the server sends `ready`. The server does not replay events. |

## API

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/notifications` | superuser | Newest 100 notifications |
| GET | `/api/v1/notifications/unread` | superuser | Newest 100 unread notifications |
| GET | `/api/v1/notifications/{notification_id}` | superuser | One notification |
| DELETE | `/api/v1/notifications/{notification_id}` | superuser | Delete one notification. Returns 204. |
| PATCH | `/api/v1/notifications/{notification_id}/read` | superuser | Mark as read. Returns 204. |
| PATCH | `/api/v1/notifications/{notification_id}/unread` | superuser | Mark as unread. Returns 204. |
| GET | `/api/v1/events/stream` | user | Server-sent events |

"User" is `current_active_user`: a session or JWT user who is active and verified. No route here declares a token scope, so an API token receives 403. See [auth](auth.md).

A notification object has the fields `id`, `read`, `message`, and `timestamp`. There is no route to create a notification.

The delivery health route is `/api/v1/diagnostics/notifications`. The [system](system.md) spec owns it.

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `cleanup_old_notifications_task` | `background` | `0 3 * * *` | Delete old read notifications | It deletes by state and age. A second run finds no more rows. |

## Configuration

Runtime settings can override all `[notifications]` keys. Code: `miramedia/notifications/config.py`.

| Key | Default | Effect |
|---|---|---|
| `[notifications] subject_prefix` | `""` | Text before each external title |
| `[notifications.native] enabled` | `true` | Inbox page, bell icon, and inbox rows |
| `[notifications.native] retention_days` | `30` | Age in days at which the cleanup task deletes a read row |
| `[notifications.smtp_config] smtp_host` | `""` | SMTP host. Password reset emails use this section too. |
| `[notifications.smtp_config] smtp_port` | `587` | SMTP port |
| `[notifications.smtp_config] smtp_user` | `""` | SMTP user |
| `[notifications.smtp_config] smtp_password` | `""` | SMTP password. Secret. |
| `[notifications.smtp_config] from_email` | `""` | Sender address |
| `[notifications.smtp_config] use_tls` | `false` | Use implicit TLS on port 465 and `STARTTLS` on other ports. The example file sets `true`. |
| `[notifications.smtp_config] allow_self_signed` | `false` | Skip the check of the certificate and the host name. The connection stays encrypted. |
| `[notifications.email_notifications] enabled` | `false` | Turn on the email provider |
| `[notifications.email_notifications] emails` | `[]` | Recipient addresses |
| `[notifications.gotify] enabled` | `false` | Turn on the Gotify provider |
| `[notifications.gotify] api_key` | None | Gotify application token. Secret. |
| `[notifications.gotify] url` | None | Base URL with no slash at the end |
| `[notifications.ntfy] enabled` | `false` | Turn on the ntfy provider |
| `[notifications.ntfy] url` | None | Full topic URL with no slash at the end |
| `[notifications.pushover] enabled` | `false` | Turn on the Pushover provider |
| `[notifications.pushover] api_key` | None | Pushover application token. Secret. |
| `[notifications.pushover] user` | None | Pushover user key |

Environment variables. The process reads them at start.

| Variable | Default | Effect |
|---|---|---|
| `MIRAMEDIA_NOTIFY_SUPPRESS_SECONDS` | `900` | Suppression window in seconds |
| `MIRAMEDIA_EVENT_BRIDGE_DISABLED` | `false` | Stop the event bridge |

## User interface

### Inbox

Route: `/dashboard/notifications` (`web/src/app/(dashboard)/dashboard/notifications/page.tsx`).

- The bell in the sidebar header opens the page. The bell shows only when the `notifications` feature flag is true. It has no unread count.
- The page reads the list every 30 seconds while the browser tab is visible. It does not use the event stream.
- A user can mark one row as read or unread, mark selected rows, or select **Mark all read**. A bulk action sends one request for each row, with at most 8 requests at a time.
- The page has a text search, a **Status** filter (Unread, Read), and a group by status.
- The page has no delete action. The delete route has no caller in the frontend.
- When the feature is off, the page shows "Notifications disabled".

Read failures:

- With rows on the page, a failed refresh shows "Failed to refresh notifications" above the old rows.
- With no rows, the failure replaces the list body with "Failed to load notifications". The page does not show "All caught up".
- Both states have a **Retry** button.
- When the feature flags cannot be read, the page shows "Features could not be loaded".

### Settings

System, Settings, Notifications has the subject prefix, the native card, and one card for each provider. Each provider card has a **Test** button. See [configuration](../configuration.md).

The email card shows **Allow self-signed certificate** while **Use TLS** is on.

### Live pages

| Page | Events that it uses | Hook |
|---|---|---|
| `/dashboard/torrents` | `torrent.created`, `torrent.updated`, `torrent.deleted`, `torrent.refresh`, `import.updated` | `web/src/hooks/use-torrents-list.ts` |
| `/dashboard/imports` | `import.updated`, `torrent.refresh`, `torrent.updated` | `web/src/hooks/use-imports-queue-observation.ts` |
| `/dashboard/encodes` | `encode.updated` | `web/src/hooks/use-encode-queue.ts` |

`useEventStream` uses `ready` to detect a reconnect. The Downloads page uses `torrent.screened`. No page uses `settings.revision.changed`.

## Failure handling and invariants

- A provider failure never fails the import, download, or prune run that sent the message.
- An inbox write failure does reach the caller of `send_notification_to_all_providers`.
- A health write failure never causes a second send.
- The suppression state is in memory. Each process has its own state, and a restart clears it.
- When the event bridge fails, events stay inside one process until the bridge connects again. The pages still refresh with their polling intervals.
- An event can be lost. A client must not use the stream as its only source of truth.
- A stream error on the server is logged, and the stream ends. The browser connects again.
- A crash between the provider calls and the inbox write leaves an external message with no inbox row. A repeated job can send the message again.

## Security

- The inbox and the stream need a verified user, because they show library activity.
- The health table and its logs hold an exception class, not an exception text.
- The settings API masks API keys and the SMTP password. See [security](../security.md) and [configuration](../configuration.md).
- The email, Gotify, and ntfy providers use the address that a superuser typed. A Gotify or ntfy server on the local network works.
- The webhook client applies the destination policy to the first URL and to each redirect.

## Tests

| Topic | Files |
|---|---|
| Provider fan-out, payloads, prefix, TLS, log safety | `tests/test_notification_fanout.py`, `tests/test_email_notification.py`, `tests/test_notification_title_sanitization.py` |
| Suppression | `tests/test_notification_throttle.py` |
| Live config | `tests/test_notification_manager_live_config.py` |
| Delivery health lifecycle | `tests/test_notification_delivery_health.py`, `tests/integration/test_notification_delivery_health_order.py` |
| Delivery health report | `tests/test_notification_delivery_diagnostics.py` |
| Read and unread routes | `tests/test_notifications_router.py`, `tests/test_notifications_repository.py` |
| TMDB failure messages | `tests/test_tmdb_error_notifications.py` |
| Webhook client | `tests/test_webhook_client.py`, `tests/test_webhook_destination_policy.py`, `tests/test_webhook_envelope_signing.py` |
| Event bus and bridge | `tests/test_event_bus.py`, `tests/test_event_bridge_retry.py` |
| Stream keepalive and disconnect | `tests/test_event_stream_heartbeat.py` |
| Inbox read failures | `web/src/app/(dashboard)/dashboard/notifications/notifications-read.test.tsx` |
| Browser stream helpers | `web/src/hooks/use-event-stream.test.tsx`, `web/src/hooks/use-event-stream-reconnect.test.tsx`, `web/src/lib/managed-event-source.test.ts`, `web/src/lib/debounced-invalidate.test.ts` |

Gaps:

- The list, unread list, single read, and delete routes have no test in the two inbox test files.

## Known gaps

Limits:

- Four kinds of notification do not reach the inbox: screening, TMDB errors, background add failures, and new versions. With no external provider, nobody sees them as notifications.
- The update notification has no memory of the version. It repeats at each check while the update is available.
- The inbox shows at most 100 rows. Older rows are not reachable in the user interface.
- The four providers have no retry.
- Email always logs in, so a relay without authentication does not work.
- Suppression counts are separate for each process.
- After a reconnect only the imports list and the torrent lists refresh their data. The encodes page waits for the next event or the next poll.
- The stream client retries without an end after a 401 response, with a delay of 16 seconds.

Defects:

- `miramedia/scheduler_tasks/media.py`: the comment of `notify_add_failure` says that it uses the in-app notification system. The function calls only the external providers.
- `miramedia/scheduler_tasks/media.py`: `notify_add_failure` and `notify_update_available` run blocking HTTP and SMTP calls on the event loop of the task. A slow provider can block that loop for up to 60 seconds for each request.
- `miramedia/notifications/service_providers/ntfy.py`: the title goes into an HTTP header. A subject prefix with characters outside Latin-1 makes each ntfy delivery fail with `UnicodeEncodeError`.
- `miramedia/notifications/service_providers/email.py`: an enabled email provider with no recipients returns success. The health report then shows an accepted message that nobody received.
- `miramedia/notifications/webhook_client.py`: the read of the response body is outside the error handling. A timeout there raises an exception from `deliver_webhook`. The client does not retry and does not return false.
- `miramedia/notifications/manager.py`: the suppression window starts before the first send. When all providers fail, equal messages in the next 900 seconds are suppressed although nobody received the first one.
- `web/src/lib/debounced-invalidate.ts`: no product code calls `debouncedInvalidate`. Only its test uses it.

Conflicts between the docs and the code:

- `web/content/docs/configuration/notifications.mdx` says that the inbox record is independent of external delivery. The code writes it after the provider calls, and four callers never write it.
- `web/content/docs/configuration/notifications.mdx` documents `subject_prefix` and `[notifications.native]`. `config.example.toml` has neither.
- A comment in `miramedia/notifications/service.py` names Apprise, Discord, and Telegram. The code has none of them.

Not verified:

- The behavior of the stream behind a reverse proxy. The code sets the headers for it, but this review did not run it.
- Pushover can return an error inside a JSON body. The adapter reads only the status code.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-NOTIF-01 | Add the outbound webhook as a fifth provider, off by default. It uses the existing client, signature, and destination policy. Private networks need an explicit opt-in. The work adds the provider class, a config section, a hidden secret, a settings form with a test action, a health row, and a guide. The health IDs are fixed in a table constraint, so the new row needs a migration. Templates and custom headers are out of scope. | Planned | Design 239 (local plan), plan 360 |
| FUT-NOTIF-02 | Give each user a separate read and deleted state. A receipt table joins a notification to a user. Each notification has an audience: everyone, superusers, or one user. External providers still send each message once. An unknown or foreign notification returns 404. The migration has two steps and keeps the current read state. | Candidate | Design 311 (local plan), plan 362 |
| FUT-NOTIF-03 | Tell a requester when a request is approved, rejected, or fulfilled. This item needs the audience from FUT-NOTIF-02. | Candidate | Design 311 (local plan) |
| FUT-NOTIF-04 | Push inbox changes over the event stream and show an unread count for each user. | Candidate | Design 311 (local plan) |
| FUT-NOTIF-05 | Let a user mute notifications by category. | Candidate | Design 311 (local plan), later slice |
| FUT-NOTIF-06 | Write an inbox row for a screened download and correct the page name in its message. | Candidate | Plan 537 (local plan) and the defect list above |
| FUT-NOTIF-07 | Write an inbox row for a failed background add and for a new version. Run both sends off the event loop. | Proposal | `miramedia/scheduler_tasks/media.py` |

Open questions:

- Must a background add failure go to the user who started it, or to all superusers?
- Can one person receive both an email and an inbox receipt for the same message?
- Do inactive users receive broadcasts?
- Who receives a message for a request that has no MiraMedia user, such as a request from Seerr?
- Does the delivery health need a retry or a history?
- Must an email provider with no recipients count as a failure?
- Must the Pushover adapter read the status in the JSON response?
