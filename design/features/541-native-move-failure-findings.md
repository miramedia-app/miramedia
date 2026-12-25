# Plan 541 findings: native move-to-completed failures

## Evidence

- libtorrent version: `2.1.1.0`.
- Experiment A, absent destination parents: `move_storage` did not raise synchronously. It posted `storage_moved_alert` with message `903b6b moved storage from "…/src" to: "…/missing-parent/nested/dest"`. `handle.status().save_path` changed to the destination, `moving_storage=False`, `errc.value()=0`, and the destination existed. libtorrent creates the missing destination path.
- Experiment B, a read-only destination parent: `move_storage` did not raise synchronously. It posted `storage_moved_failed_alert` with message `903b6b storage move failed. mkdir (): Permission denied`. The save path remained `…/src`, `moving_storage=False`, `errc.value()=0`, and the destination did not exist. The session ran as uid 501, so the permission failure was effective.
- Temporary app trace: five `_ensure_moved_to_completed` calls against a permanently unmoved status returned `[False, False, False, False, False]` and called `move_storage` five times while the test clock advanced 61 seconds per call.

## App behavior

With a permanently failing move the torrent reports `(status, progress) = (downloading, 100.0)` on every poll, re-issues the move after the 60-second retry window, and logs one initial info message followed by a warning on each retry. The move-failure alert is not read by the current app.

## Decision

**Row A. No code change.** Experiment A shows that libtorrent creates missing destination directories. Experiment B shows that a persistent move failure leaves the app holding the torrent at downloading/100%, because the status error code stays zero and the app does not consume `storage_moved_failed_alert`.

Follow-up: add move-failure detection. Read `storage_moved_failed_alert` (or count failed attempts) in the native backend. After five failed attempts for a hash, report `TorrentStatus.error` and send one notification. The implementation must account for `save_resume_data` popping and discarding alert batches. Do not change the deliberate downloading/100% hold before failure is confirmed.
