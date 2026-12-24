# Encode

| | |
|---|---|
| Status | Shipped, off by default. |
| Code | `miramedia/encode/`, `miramedia/scheduler_tasks/encode.py`, `web/src/app/(dashboard)/dashboard/encodes/page.tsx`, `web/src/components/encode/`, `web/src/hooks/use-encode-queue.ts`, `web/src/hooks/use-encode-preview.ts`, `web/src/hooks/use-encode-preview-compare.ts` |
| API prefix | `/api/v1/encode` |
| Baseline | Version 1.2.0 |

## Purpose

Encode converts imported movie and episode files to one shared profile. A profile is a target video codec, audio codec, container, and maximum height. A scan finds files that do not match the profile and queues them. A worker runs `ffmpeg`, verifies the output, and replaces the library file. A read-only preview shows what a scan would select, also while native encoding is off.

## Scope and ownership

This domain owns:

- The encode policy and the native `ffmpeg` backend.
- The encode queue, its worker loop, publication of the output, and crash recovery.
- The encode preview, its worker loop, and the comparison of two stored reports.
- The tables `encode_job`, `encode_queue_state`, `encode_preview_run`, and `encode_preview_item`.

This domain does not own:

- Library files, naming, the inventory path table, and the title lock. See [library](library.md) and [data model](../data-model.md).
- Media probing with `ffprobe`. `miramedia/torrents/mediainfo.py` belongs to [downloads](downloads.md).
- The status page and `/api/v1/diagnostics/encode`. That route returns the snapshot from `EncodeService.status`. See [system](system.md).
- The task runtime, scheduler leadership, and worker health. See [background jobs](../background-jobs.md).
- Transcodes for playback in the browser. See [streaming and playback](streaming-and-playback.md).

## Concepts

| Term | Meaning |
|---|---|
| Policy | The settings in `[encode]`. `file_matches_policy` in `miramedia/encode/policy.py` applies them to one file. |
| Policy snapshot | A copy of the policy plus `crf` and `preset`. A job and a preview run each store one. |
| Source | The current library video file of an imported file row. |
| Working file | The `ffmpeg` output next to the source. The name is `<source stem>.miramedia-encode-<first 8 hex digits of the job id><extension>`. |
| Backup | A hidden second name for the source during publication: `.<source name>.encode-<job id hex>.backup`. |
| Manifest | A hidden JSON file, `.miramedia-encode-<job id hex>.json`. It records the publication paths for recovery. |
| Publication | The steps that put the verified output at its library path and update the database. |
| Backend | A transcode engine. `NativeEncodeBackend` is the only one. |
| Preview run | One stored, bounded, read-only evaluation of imported files. The UI also calls it a report. |
| Disposition | The preview result for one file. |
| Tombstone | An expired preview run. Its header remains for a short time. Its items are gone. |

## Data model

### `encode_job`

| Column | Type | Meaning and constraints |
|---|---|---|
| `id` | UUID | Primary key. |
| `kind` | string(16) | `movie` or `episode`. Check constraint. |
| `file_id` | UUID | The `movie_file` or `episode_file` id. There is no foreign key. |
| `status` | string(16) | See the state table. Check constraint. Default `pending`. |
| `executor` | string(32) | Default `native`. |
| `external_ref` | string, null | Reserved for an external executor. No code writes it. |
| `policy_snapshot` | JSONB | The policy at enqueue. The claim replaces it with the current policy. |
| `working_path` | string, null | The working file. Cleared when the job ends. |
| `source_path` | string, null | The resolved source. Recovery uses it. |
| `progress_pct` | float | 0 to 100. |
| `fps` | float, null | Last `ffmpeg` value. |
| `speed` | string, null | Last `ffmpeg` value, for example `1.5x`. |
| `eta_seconds` | integer, null | No code writes it. |
| `source_size_bytes` | bigint | Size of the source when the run starts. |
| `output_size_bytes` | bigint, null | Size of the published output. |
| `error` | text, null | Failure text, at most 2,000 characters. |
| `claim_token` | UUID, null | Set on claim. Cleared when the job ends. |
| `heartbeat_at` | timestamp, null | Updated on claim, progress, and finish. |
| `cancel_requested` | boolean | An operator asked for cancellation. |
| `created_at`, `started_at`, `finished_at` | timestamp | Life cycle times. |
| `attempt_count` | integer | Number of claims. |

Indexes: `uq_encode_job_active_file` allows one `pending` or `running` job for each `kind` and `file_id`. `ix_encode_job_status_created` and `ix_encode_job_file` support lists and lookups.

| State | Meaning | Allowed next states | Changed by |
|---|---|---|---|
| `pending` | The job waits for the worker. | `running`, `cancelled` | Scan, retry, or recovery creates it. |
| `running` | The worker claimed the job. | `completed`, `failed`, `cancelled`, `pending` | The worker. Recovery returns it to `pending` after a crash. |
| `completed` | The output is in the library and the database agrees. | None | The publication transaction. |
| `failed` | The job stopped with an error. The original stays. | `pending` | The worker. |
| `cancelled` | An operator cancelled the job. The original stays. | `pending` | The cancel route for a pending job. The worker or recovery for a running job. |

```mermaid
stateDiagram-v2
    [*] --> pending: scan
    pending --> running: claim
    pending --> cancelled: cancel
    running --> completed: publication commit
    running --> failed: error
    running --> cancelled: cancel
    running --> pending: crash recovery
    failed --> pending: retry
    cancelled --> pending: retry
```

### `encode_queue_state`

| Column | Type | Meaning and constraints |
|---|---|---|
| `id` | string(16) | Primary key. Always `current`. Check constraint. |
| `paused` | boolean | True stops new claims. Default false. |

### `encode_preview_run`

| Column | Type | Meaning and constraints |
|---|---|---|
| `id` | UUID | Primary key. The API name is `preview_id`. |
| `owner_user_id` | UUID | Foreign key to `user.id`, delete cascade. |
| `kind` | string(16), null | `movie`, `episode`, or null for both. |
| `limit_files` | integer | 1 to 2,000. |
| `time_budget_seconds` | float | More than 0, at most 1,800. |
| `created_at`, `queued_at`, `started_at`, `finished_at` | timestamp | Life cycle times. |
| `retain_until` | timestamp, null | Finish time plus 24 hours. |
| `expired_at` | timestamp, null | When the run became a tombstone. |
| `not_before` | timestamp, null | Earliest time of a claim after a restart. |
| `restart_count` | integer | 0 or 1 in practice. |
| `wrapper_status` | string(16), null | `queued`, `running`, `failed`, `expired`, or null. |
| `engine_status` | string(16), null | `completed`, `cancelled`, or null. |
| `policy_snapshot` | JSONB, null | The frozen policy. Set when the run starts. |
| `cancel_requested`, `cancel_acknowledged_at` | boolean, timestamp | The cancel request and its time. |
| `claim_token`, `claim_owner`, `lease_expires_at` | UUID, UUID, timestamp | The lease of the worker. |
| `processed_count` | integer | Files evaluated. |
| `counts` | JSONB | One total for each disposition. |
| `counts_complete` | boolean | True after the engine ends normally or is cancelled. |
| `truncated`, `truncation_reason` | boolean, string | The reason is `file_cap` or `time_cap`. |
| `caveats` | JSONB | Report-level caveat tokens. |
| `failure_reason` | string(32), null | `worker_error`, `restart_exhausted`, `owner_lost_during_cancel`, or `not_claimed`. |
| `failure_class` | string(128), null | An exception class name. Never the message. |
| `schema_version` | integer | Always 1. Check constraint. |

`ck_encode_preview_run_status_pair` limits the status pairs:

| `wrapper_status` | `engine_status` | Meaning | Next |
|---|---|---|---|
| `queued` | null | Waits for the preview worker. | `running`, `failed` |
| `running` | null | A worker holds the lease. | Completed, cancelled, `failed`, or `queued` after one lost lease |
| null | `completed` | The engine ended. The report can be truncated. | `expired` |
| null | `cancelled` | The engine stopped at a safe point. Partial items stay. | `expired` |
| `failed` | null | The run did not end normally. | `expired` |
| `expired` | null, `completed`, or `cancelled` | Tombstone. The items are deleted. | Row deleted |

Unique partial indexes allow one `queued` or `running` run in the whole system (`uq_encode_preview_run_global_active`) and one for each owner (`uq_encode_preview_run_owner_active`).

### `encode_preview_item`

| Column | Type | Meaning and constraints |
|---|---|---|
| `id` | UUID | Primary key. |
| `run_id` | UUID | Foreign key to `encode_preview_run.id`, delete cascade. |
| `ordinal` | integer | Zero-based evaluation order. Unique with `run_id`. |
| `payload` | JSONB | One `PreflightItem` from `miramedia/encode/preflight_schemas.py`. |

## Behavior

### Policy decision

`file_matches_policy` checks the rules in this order. The first mismatch gives the reason.

1. HDR. An HDR file is protected when `reencode_hdr` is false. The reason is `hdr`. Only `ffprobe` facts can mark a file as HDR.
2. Video codec. The normalized codec must equal `target_video_codec`. The reason is `codec`.
3. Audio codec. The first audio stream must be AAC when `target_audio_codec` is `aac`. The value `copy` skips this rule. The reason is `audio`.
4. Container. The normalized container must equal `target_container`. The value `keep` skips this rule. The reason is `container`.
5. Height. With `max_height` above 0, the height must be known and not above the limit. The reason is `height`.

| ID | Requirement |
|---|---|
| REQ-ENC-001 | Native encoding must be off by default (`[encode.native] enabled` is `false`). |
| REQ-ENC-002 | The policy must apply the rules in the order HDR, codec, audio, container, height, and return the first mismatch reason. |
| REQ-ENC-003 | The policy must protect an HDR file when `reencode_hdr` is false, also when other rules do not match. Exception: filename facts never mark a file as HDR, so the protection does not apply when `ffprobe` fails or gives no height. See Known gaps. |
| REQ-ENC-004 | The policy must report a height mismatch when `max_height` is above 0, the height is unknown, and no earlier rule fails. |
| REQ-ENC-005 | Container names must be normalized: Matroska to `mkv`, and MPEG-4, isom, and QuickTime names to `mp4`. |
| REQ-ENC-006 | The policy must use probe facts from `analyze_async`. That function falls back to filename facts when `ffprobe` fails or gives no height. |

### Queue scan

The task `scan_encode_queue_task` calls `EncodeService.scan_library`. The route `/api/v1/encode/scan` enqueues the same task.

1. Return 0 when native encoding is off.
2. Read ids of files with import status `imported`. Read movies first, then episodes, in id order and in pages of 100.
3. Resolve the source from the inventory path. Fall back to the known naming stems in the title folder, or in the season folder for an episode.
4. Probe the source. Log a probe exception and continue with the next file.
5. Skip a file that matches and a file with the reason `hdr`.
6. Insert a `pending` job in its own transaction. Skip a file that already has an active job.
7. Publish `encode.updated` once when the scan queued at least one job.

| ID | Requirement |
|---|---|
| REQ-ENC-010 | A scan that starts while native encoding is off must not read the library or queue jobs. The scan checks the switch only at its start, so turning native encoding off does not stop a running scan. |
| REQ-ENC-011 | The scan must select only file rows with import status `imported`. |
| REQ-ENC-012 | The scan must close its selection session before it yields ids and before file I/O. |
| REQ-ENC-013 | The scan must queue at most one active job for each file. The database index must enforce this rule. |
| REQ-ENC-014 | The scan must skip a file without a resolvable source inside the title folder, or inside the season folder for an episode. |
| REQ-ENC-015 | A second scan in the same process must be skipped while one scan runs (`run_unless_locked` with key `encode-scan`). |
| REQ-ENC-016 | The scan must run also while the queue is paused or outside the schedule window. Those controls stop claims only. |

### Queue worker

`run_encode_worker_loop` runs in the process that holds scheduler leadership. It is a supervised loop, not a DBOS task, so long encodes do not use a task lane. After recovery it repeats these steps:

1. When native encoding is off, sleep 5 seconds.
2. When the queue is paused, sleep 1 second.
3. When the time is outside the window, sleep 15 seconds.
4. Claim the oldest `pending` job by `created_at` until `max_concurrent` jobs run. The claim uses `FOR UPDATE SKIP LOCKED`.
5. Start one task for each claim. Sleep 1 second.

| ID | Requirement |
|---|---|
| REQ-ENC-020 | The worker must claim jobs only while native encoding is on, the queue is not paused, and the time is inside the window. |
| REQ-ENC-021 | The worker must not claim a job while `max_concurrent` or more of its jobs run (1 to 8, default 1). A lower value must not stop jobs that already run. |
| REQ-ENC-022 | A claim must replace the stored policy snapshot with the current policy, set a claim token and start time, clear the error, and add 1 to `attempt_count`. |
| REQ-ENC-023 | The window start must be inclusive and the end exclusive. A start after the end must mean an overnight window. |
| REQ-ENC-024 | Two empty window values must mean any time. |
| REQ-ENC-025 | A pause, a window end, or turning native encoding off must not stop a running job. |
| REQ-ENC-026 | The pause state must be stored in `encode_queue_state` and survive a restart. |

### Encode run

`EncodeService.run_job` takes the title lock from `media_mutation_lock` and waits for it. It holds the lock until publication and cleanup end. A job without a file row runs without the lock and fails. Prune uses the same lock without waiting. See [prune](prune.md).

1. Check that `ffmpeg` is available.
2. Resolve the source and check that it is a file inside the title folder, or inside the season folder for an episode.
3. Record the source identity: device, inode, size, modification time, and change time.
4. Check free space in the source folder.
5. Probe the source and apply the claimed policy again.
6. Choose the working file extension: `.mkv`, `.mp4`, or the source extension for `keep`.
7. Reserve the working file with exclusive creation and record its device and inode.
8. Start `ffmpeg` and record progress.
9. Verify the output. Publish it. Finalize the files.

The `ffmpeg` command is an argument list without a shell:

- It maps the first video stream and all audio streams (`-map 0:v:0`, `-map 0:a?`). It maps no subtitle, attachment, or data stream.
- It uses `libx264` or `libx265` with the claimed preset and CRF.
- It adds `scale=-2:<max_height>` only when the source height is above the limit.
- The audio target `aac` gives stereo AAC at 160 kbit/s for each mapped audio stream. The target `copy` copies each stream.
- It adds `-movflags +faststart` for an MP4 output.

| ID | Requirement |
|---|---|
| REQ-ENC-030 | A run must hold the title lock for the whole run and must wait for the lock. Exception: when the file row is gone, the run takes no lock and the job fails. |
| REQ-ENC-031 | A run must fail when free space is less than the source size plus the larger of 20 percent of that size and 256 MiB. |
| REQ-ENC-032 | A run must fail when the source now matches the claimed policy or is protected HDR. |
| REQ-ENC-033 | A run must use only a source that resolves inside the title folder, or inside the season folder for an episode. When the inventory path is outside that folder, the run must look for a known naming stem in the folder. It must fail when it finds no source. |
| REQ-ENC-034 | With `keep`, a run must fail when the source extension is not `.mkv` or `.mp4`. |
| REQ-ENC-035 | The working file must be created with `O_EXCL`, and with `O_NOFOLLOW` where the platform has it. An existing path must fail the job and stay on disk. |
| REQ-ENC-036 | Cleanup at the end of a run must delete the working file only when its device and inode match the reservation. Startup recovery has no reservation and uses the rule in REQ-ENC-070. |
| REQ-ENC-037 | While `ffmpeg` runs, the worker must read the cancel flag about every 0.5 seconds and write progress at most once in 2 seconds. |
| REQ-ENC-038 | Progress must stay at or below 99.9 percent until `ffmpeg` reports the end. |
| REQ-ENC-039 | A nonzero `ffmpeg` exit code must fail the job. |

### Verification

| ID | Requirement |
|---|---|
| REQ-ENC-040 | A run must fail when the analysis of the output gives no height. |
| REQ-ENC-041 | When both durations are known, a run must fail if they differ by more than the larger of 1 second and 2 percent of the source duration. |
| REQ-ENC-042 | With `replace_only_if_smaller`, a run must fail when the output size is equal to or above the source size. |
| REQ-ENC-043 | A run must check the cancel flag again after verification and before publication. |
| REQ-ENC-044 | A run must fail when the inode, modification time, or size of the source changed during the encode. The publication step must also compare the full five-part identity. |
| REQ-ENC-045 | A run must fail when the working file is no longer the reserved file. |

### Publication

`commit_encoded_file` in `miramedia/encode/commit.py` publishes the output.

1. Read the file row and calculate the new name from the output quality, codec, and HDR state. Keep source, variant, and extra from the row.
2. Reject the publication when another file of the same title has the same quality, codec, variant, and extra.
3. End the read transaction. The disk steps run in an owned thread task.
4. Write the manifest. Move sidecars to temporary names when the stem changes.
5. Create the backup with a hard link. When a hard link is not possible, copy to a `.copying` file and rename it.
6. Rename the working file to the destination. Rename the sidecars to the new stem.
7. In one transaction, check the row identity again, update quality, codec, and HDR, clear `sha1`, update the inventory path, and set the job to `completed`.
8. After the commit, delete the original when the name changed. Delete the backup and the manifest.

The original library name is gone after step 8. A torrent hard link keeps its own name and the original bytes, because the output is a new file.

| ID | Requirement |
|---|---|
| REQ-ENC-050 | The source, working file, and destination must be in the same folder. |
| REQ-ENC-051 | Publication must fail when the destination exists and is not the source, or when a sidecar target exists. Exception: when a file with the source stem has the destination as its new name, publication does not detect the conflict. See Known gaps. |
| REQ-ENC-052 | Publication must rename matching sidecar files when the stem changes. |
| REQ-ENC-053 | The backup must exist before the output replaces the library name. |
| REQ-ENC-054 | The metadata, inventory path, and `completed` status must commit in one transaction. |
| REQ-ENC-055 | A failure before the commit starts must roll back the database and restore the original file and sidecars. Exception: when the restore fails, or a leftover `.copying` file cannot be removed, the job becomes `failed` and the files stay as they are. See Known gaps. |
| REQ-ENC-056 | A failure during the commit must be treated as uncertain. The worker must keep the output, backup, and manifest, and leave the job status to startup recovery. |
| REQ-ENC-057 | The original must be deleted only after the publication commit. The backup must be deleted after the commit, or during a rollback or recovery that finds the original still at its own name. |
| REQ-ENC-058 | When the database rollback after a failed publication does not finish in 10 seconds, the run must stop it and invalidate the connection. |
| REQ-ENC-059 | A publication must clear `sha1` and an `import_error` that mentions `sha1`. |

### Cancel, retry, pause, and resume

| ID | Requirement |
|---|---|
| REQ-ENC-060 | Cancel of a `pending` job must set `cancelled` at once. |
| REQ-ENC-061 | Cancel of a `running` job must set `cancel_requested`. When the worker reads the flag before publication starts, it must stop `ffmpeg`, remove the working file, and set `cancelled` with the error `Cancelled by user`. A later cancel must not stop the publication. |
| REQ-ENC-062 | The backend must send terminate to `ffmpeg`, wait 5 seconds, and then kill it. |
| REQ-ENC-063 | Cancel must return 404 when the job is missing or not active. |
| REQ-ENC-064 | Retry must accept only `failed` and `cancelled` jobs. It must return the same row to `pending`. |
| REQ-ENC-065 | Retry must return 409 when the job or another job for the same file is active, and 404 when no retry is possible for another reason. |
| REQ-ENC-066 | Pause, resume, cancel, and retry must commit before they publish `encode.updated`. |

### Shutdown and crash recovery

On shutdown the worker cancels its job tasks. A cancelled job stops `ffmpeg`, removes its working file, and stays `running`. The next leader recovers it. Recovery runs one time, when the worker loop starts:

1. Read `running` native jobs.
2. Requeue a job that has no source path and no working path.
3. For other jobs, check that the paths are inside a configured library, are not symlinks, and match the job id. Take the title lock and check that the source is still the current source.
4. Restore an interrupted publication from the manifest. Delete the working file.
5. Set the job to `pending`, or to `cancelled` when a cancel was requested.
6. Search all library roots for manifests of `completed` jobs, in batches of 32. Finish their cleanup.

| ID | Requirement |
|---|---|
| REQ-ENC-070 | Recovery must restore or finish a publication only when the manifest, its paths, and the job id pass validation. It must delete a working file only when the file is in the source folder and its name matches the source and the job id. That deletion does not need a manifest. |
| REQ-ENC-071 | Recovery must leave a job `running` when it cannot prove that the paths are safe. |
| REQ-ENC-072 | Recovery must run its file changes in owned tasks and hold the title lock until the disk step settles, also after cancellation. |
| REQ-ENC-073 | Recovery must be safe to repeat. Exception: after a crash between two file steps of a restore, the next recovery can refuse the job and leave it `running`. See Known gaps. |
| REQ-ENC-074 | Cleanup of a committed publication must use the inventory path from the database as the expected destination. |

### Preview run

A superuser creates a run with `/api/v1/encode/previews`. `run_encode_preview_loop` runs in the scheduler leader. It checks for work every 2 seconds and runs one preview at a time.

1. Create a `queued` row. The defaults are 2,000 files, 1,800 seconds, and both kinds.
2. The worker claims the row with a lease of 60 seconds. A heartbeat renews the lease every 15 seconds.
3. The engine `run_preflight` freezes the policy and stores it with the start time.
4. For each file, the engine resolves the source, reads its size, probes it, and applies the policy.
5. The worker stores each item with the new totals in one transaction.
6. The engine ends at the last file, the file cap, the time budget, or a cancel request. The worker stores the end state.

| Disposition | Meaning |
|---|---|
| `matches` | The file matches the frozen policy. |
| `skipped_hdr` | HDR protection applies. |
| `would_encode` | A scan would select the file. The item has a mismatch reason and expected track changes. |
| `probe_failed` | The file size or probe raised an exception. The item has only the class name. |
| `source_missing` | No regular source file was found. |

An item stores the kind, file id, disposition, mismatch reason, source size, allowed probe facts, track changes, caveats, and error class. It never stores a path.

Each report has the caveats `may_be_stale`, `embedded_subtitles_unknown`, `audio_channels_unknown`, `hardlink_not_detected`, and `embedded_subtitles_not_preserved`. An item gets `filename_derived` when its probe facts came from the filename.

| ID | Requirement |
|---|---|
| REQ-ENC-080 | A preview must work while native encoding is off and while `ffmpeg` is not available. |
| REQ-ENC-081 | A preview must not queue jobs, start `ffmpeg`, write media files, or change settings. |
| REQ-ENC-082 | A preview must evaluate at most `limit_files` files. The limit is 1 to 2,000. |
| REQ-ENC-083 | A preview must check the time budget and its in-memory cancel flag before each file. The worker must read the stored cancel request at the start and at each heartbeat, so a cancel can take 15 seconds to reach the engine. A probe that already runs must finish. |
| REQ-ENC-084 | A preview must use the policy that it froze at the start, also when settings change during the run. |
| REQ-ENC-085 | Only one preview can be `queued` or `running` in the system. A second create must return 409. |
| REQ-ENC-086 | Each worker write must check the claim token, the `running` status, and an unexpired lease in the database. |
| REQ-ENC-087 | A worker that loses its lease must stop and must not write more results. |
| REQ-ENC-088 | After the first lost lease without a cancel request, the run must return to `queued`, delete its items, reset its results, and wait 300 seconds. |
| REQ-ENC-089 | After the second lost lease, the run must fail with `restart_exhausted`. A lost lease after a cancel request must fail with `owner_lost_during_cancel`. |
| REQ-ENC-090 | A run that waits 1,800 seconds in the queue must fail with `not_claimed`. The time starts at the later of `queued_at` and `not_before`. |
| REQ-ENC-091 | A finished or failed run must expire 24 hours after its end. Its items must be deleted. The tombstone row must be deleted 1 hour later. |
| REQ-ENC-092 | The system must store at most 20 finished, failed, and expired runs. A create that cannot free space must return 409 with `Encode preview storage is full`. |
| REQ-ENC-093 | Cancel must return 202 for an active run and 409 for a finished, failed, or expired run. |
| REQ-ENC-094 | A preview route must return 503 with `Encode preview store unavailable` when SQLAlchemy raises `DBAPIError`. Exceptions: an `IntegrityError` during the insert of a create returns 409, and a refused connection or a connection pool timeout returns 500. See Known gaps. |

The header field `cancel_state` has these values:

| Value | Meaning |
|---|---|
| `none` | No cancel request. |
| `acknowledged` | The request is stored. The run is still active. |
| `terminal` | The engine stopped because of the request. |
| `too_late` | The run completed before the request had an effect. |
| `lost` | The run failed or expired without proof of the cancel. |

### Preview comparison

The comparison runs in the browser. It has no endpoint and no table. `web/src/lib/encode-preview-compare-load.ts` reads the two reports. `web/src/lib/encode-preview-compare.ts` compares them with pure functions.

| Bound | Value |
|---|---|
| Items for each report | 2,000 |
| Items for each request | 200 |
| Item pages for each report | 10 |
| Item requests at the same time | 2 allowed. The loader sends one at a time. |
| Load attempts | 2 |
| HTTP calls for one comparison | 50 |
| Saved report list | 2 pages of 20 |
| Rows for each display page | 50 |

1. Read both headers and check that the reports can be compared.
2. Read all item pages of both reports.
3. Read both headers again. When a header changed, discard the data and try one more time.
4. Match rows by kind and file id. Compare the stored facts and the 12 policy fields.

| Outcome | Example reasons |
|---|---|
| `stored_rows_complete` | None. All rows were read. |
| `incomplete` | `cancelled`, `pages_remaining` |
| `unavailable` | `expired`, `store_unavailable`, `report_not_visible`, `report_changed`, `counts_mismatch`, `page_mismatch`, `over_budget`, `validation_failed`, `unknown_identity` |
| `not_comparable` | `not_finished`, `failed`, `same_report`, `policy_missing`, `counts_incomplete` |
| `incompatible_version` | `schema_version` |
| `owner_denied` | `owner_mismatch` |

Rows have one of these classes: `duplicate_identity`, `stored_facts_differ`, `observed_only_on_left`, `observed_only_on_right`, `stored_facts_equal`. The newer report is on the right by default. A swap does not send a new request.

| ID | Requirement |
|---|---|
| REQ-ENC-100 | The comparison must use only stored report data. It must not probe files. |
| REQ-ENC-101 | The comparison must accept only finished reports that have schema version 1, the same owner, a policy, and complete counts. It must reject expired and failed reports. |
| REQ-ENC-102 | The comparison must show no totals when the outcome is not `stored_rows_complete`. |
| REQ-ENC-103 | The comparison must check that the stored totals agree with the loaded rows. |
| REQ-ENC-104 | The comparison must not claim library coverage, unchanged content, saved bytes, or that a policy change caused a difference. |
| REQ-ENC-105 | The UI must block a comparison when the saved report list is incomplete. |

### Queue snapshot

`EncodeService.status` returns the snapshot for `/api/v1/encode/status` and for `/api/v1/diagnostics/encode`. It holds the enabled, paused, and window states, `ffmpeg` availability, the backend name, running and pending counts, the running jobs, the last 5 failures, and the bytes reclaimed. See [system](system.md).

| ID | Requirement |
|---|---|
| REQ-ENC-110 | `bytes_reclaimed` must be the sum of source size minus output size for completed jobs with a smaller output. |
| REQ-ENC-111 | `ffmpeg_available` must be false when no backend is active, also when `ffmpeg` is installed. |

## API

All routes need an active superuser (`current_superuser`). An API token also needs the scope in the table.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/api/v1/encode/jobs` | superuser, API token (`ops:read`) | List jobs, newest first. Query: `status` or `group` (`active`, `history`), `offset`, `limit` (1 to 200, default 50). |
| GET | `/api/v1/encode/jobs/{job_id}` | superuser, API token (`ops:read`) | Read one job. `title` is null on this route. |
| GET | `/api/v1/encode/status` | superuser, API token (`ops:read`) | Read the queue snapshot. |
| POST | `/api/v1/encode/scan` | superuser, API token (`library:write`) | Enqueue a scan. Returns 202. |
| POST | `/api/v1/encode/queue/pause` | superuser, API token (`library:write`) | Stop new claims. Returns 204. |
| POST | `/api/v1/encode/queue/resume` | superuser, API token (`library:write`) | Allow new claims. Returns 204. |
| POST | `/api/v1/encode/jobs/{job_id}/cancel` | superuser, API token (`library:write`) | Cancel an active job. Returns 204 or 404. |
| POST | `/api/v1/encode/jobs/{job_id}/retry` | superuser, API token (`library:write`) | Queue a failed or cancelled job again. Returns 204, 404, or 409. |
| POST | `/api/v1/encode/previews` | superuser, API token (`library:write`) | Create a preview run. Body: `kind`, `limit_files`, `time_budget_seconds`. Returns 202, 409, 422, or 503. |
| GET | `/api/v1/encode/previews` | superuser, API token (`ops:read`) | List the caller's runs. Query: `offset`, `limit` (1 to 20, default 20). |
| GET | `/api/v1/encode/previews/{preview_id}` | superuser, API token (`ops:read`) | Read one header of the caller. |
| GET | `/api/v1/encode/previews/{preview_id}/items` | superuser, API token (`ops:read`) | Read items. Query: `offset`, `limit` (1 to 200, default 50). An expired run returns an empty page. |
| POST | `/api/v1/encode/previews/{preview_id}/cancel` | superuser, API token (`library:write`) | Request cancellation. Returns 202, 404, 409, or 503. |

| ID | Requirement |
|---|---|
| REQ-ENC-120 | The job list must reject an unknown `status` and the use of `status` together with `group` with 422. An empty `status` must count as no `status`. |
| REQ-ENC-121 | The scan route must return 202 also when native encoding is off. The task then does nothing. |
| REQ-ENC-122 | The feature flag `encodes` in `/api/v1/features` must equal `[encode.native] enabled`. |

## Background tasks

| Task | Lane | Schedule | Purpose | Safe to repeat because |
|---|---|---|---|---|
| `scan_encode_queue_task` | background | `0 */N * * *`, where N is `scan_interval_hours` | Queue files that do not match the policy. | The active-file index prevents a second active job. |

Two supervised loops also run in the scheduler leader. They are not DBOS tasks.

| Loop | Purpose | Safe to restart because |
|---|---|---|
| `run_encode_worker_loop` | Recover, claim, and run encode jobs. | Manifests and job rows let recovery restore or finish each publication. |
| `run_encode_preview_loop` | Maintain and run previews. | A lease fences each write. A new claim starts the preview again. |

## Configuration

| Key | Default | Effect |
|---|---|---|
| `[encode] target_video_codec` | `"h264"` | `h264` or `h265`. |
| `[encode] target_audio_codec` | `"aac"` | `aac` or `copy`. |
| `[encode] target_container` | `"mp4"` | `mp4`, `mkv`, or `keep`. |
| `[encode] max_height` | `0` | 0, 480, 720, 1080, or 2160. 0 means no limit. |
| `[encode] reencode_hdr` | `false` | Allow HDR files. There is no tone mapping. |
| `[encode] max_concurrent` | `1` | Running jobs, 1 to 8. |
| `[encode] window_start` | `""` | Start of the claim window, `HH:MM`. |
| `[encode] window_end` | `""` | End of the claim window, `HH:MM`. |
| `[encode] scan_interval_hours` | `24` | Hours between scans, at least 1. |
| `[encode] replace_only_if_smaller` | `false` | Keep the source when the output is not smaller. |
| `[encode.native] enabled` | `false` | Turn on native encoding. |
| `[encode.native] crf` | `20` | 0 to 51. |
| `[encode.native] preset` | `"medium"` | `ultrafast`, `superfast`, `veryfast`, `faster`, `fast`, `medium`, `slow`, `slower`, or `veryslow`. |

Both window values must be set, or both must be empty. The window uses `[misc] timezone`. See [configuration](../configuration.md).

## User interface

- `/dashboard/encodes` lists jobs on server pages. The status facet selects active or history jobs. A superuser can scan, pause, resume, cancel, retry, and use bulk cancel and bulk retry. The page refreshes every 5 seconds while a job runs, every 60 seconds at other times, and on `encode.updated`. Other users see "Admin access required."
- The sidebar shows Encodes only to superusers while native encoding is on (`web/src/components/nav/app-sidebar.tsx`).
- System, Settings, Encodes holds the profile, the Native Encodes switch, Encode Preview, and Compare Stored Reports (`web/src/app/(dashboard)/dashboard/system/settings/tabs/encodes-tab.tsx`).
- `web/src/components/encode/encode-preview-panel.tsx` starts a preview with the maximum bounds and no kind filter. It polls an active report every 5 seconds and shows 50 items on each page.
- `web/src/components/encode/encode-preview-decision-details.tsx` opens details below one item. It shows the frozen policy, observed source, and expected effects. It sends no request. Unknown facts are shown as unknown.
- `web/src/components/encode/encode-preview-compare.tsx` compares two reports.
- System, Status, Encodes shows the read-only snapshot (`web/src/app/(dashboard)/dashboard/system/status/encode-panel.tsx`).

## Failure handling and invariants

- The library path holds the original or a verified output. A restart can be necessary to restore the original after a crash between the disk steps. A failed or interrupted restore is an exception. See Known gaps.
- One title has at most one encode run or prune deletion at a time.
- Disk steps run in worker threads. Work that must finish uses `wait_owned` or `settle_owned` from `miramedia/owned_tasks.py`. See [architecture](../architecture.md).
- No database session stays open during a probe, an encode, or a publication copy. The title lock holds its own database connection for the whole run.
- A process exit during an encode does not fail the job. The job runs again from the start.
- A job for a deleted file row fails. It changes no file.
- An error in the maintenance or claim code ends the worker loop. The scheduler supervisor then stops the scheduler workers. See [background jobs](../background-jobs.md).

## Security

- Every route needs a superuser. API tokens also need a matching scope. See [security](../security.md).
- A preview belongs to its creator. Another superuser gets 404.
- Codec, preset, and CRF values come from allowlists and ranges. `ffmpeg` starts without a shell.
- The source must resolve inside the title folder. Recovery also checks the configured library roots and rejects symlinks and paths that are not canonical.
- Preview data has no paths and no exception text.
- A job error can contain exception text with a path. Only superusers can read it.

## Tests

| Topic | Files |
|---|---|
| Policy, window, config, feature flag | `tests/test_encode_policy.py`, `tests/test_encode_window.py`, `tests/test_encode_config.py`, `tests/test_encode_feature_flag.py` |
| Command, progress, process cleanup | `tests/test_encode_ffmpeg_cmd.py`, `tests/test_encode_progress.py`, `tests/test_encode_backend.py` |
| Scan, run, cancel, ownership | `tests/test_encode_service.py` |
| Publication and rollback | `tests/test_encode_commit.py` |
| Crash recovery | `tests/test_encode_worker_recovery.py` |
| Routes and lists | `tests/test_encode_router.py`, `tests/test_encode_pagination.py` |
| Preview | `tests/test_encode_preflight.py`, `tests/test_encode_preview_surface.py`, `tests/test_encode_preview_worker.py`, `tests/integration/test_encode_preview_concurrency.py` |
| UI | `web/src/lib/encode-queue.test.ts`, `web/src/lib/encode-preview-compare.test.ts`, `web/src/lib/encode-preview-compare-load.test.ts`, `web/src/hooks/use-encode-preview.test.tsx`, `web/src/hooks/use-encode-preview-compare.test.tsx`, `web/src/components/encode/encode-preview-decision-details.test.tsx` |

Gaps found in the test names: no test covers a source without audio, a second scan after a failed size check, or eviction of finished reports at the storage cap.

## Known gaps

Defects:

- `miramedia/encode/policy.py`: a file without an audio stream never matches `target_audio_codec = "aac"`. Each scan queues it again after a successful encode, with a new quality loss each time.
- `miramedia/encode/repository.py` (`enqueue`): only active jobs prevent a new job. A file that fails, for example because of `replace_only_if_smaller`, is queued and encoded again at each scan.
- `miramedia/encode/service.py`: output verification uses `analyze_async`, which can return filename facts. When `ffprobe` fails on the output, a height in the filename passes the check and the duration check is skipped.
- `miramedia/torrents/mediainfo.py` (`_parse_with_filename`): filename facts always have `hdr` false. When `ffprobe` fails on an HDR file, the policy does not protect it, and a scan can queue it and a run can replace it.
- `miramedia/encode/commit.py` (`apply_on_disk`): each file that starts with the source stem and a dot counts as a sidecar, also another video. For a source `Old.mkv` with `Old.mp4` in the same folder and the destination `New.mp4`, `Old.mp4` replaces the new output. The job completes, and the original and the output are lost.
- `miramedia/encode/preview_repository.py` (`_enforce_retention_cap`): at 20 stored runs, eviction changes finished runs to tombstones, but tombstones still count. A create then returns 409 and rolls the eviction back, unless a tombstone is at least 1 hour old.
- `miramedia/encode/worker.py` (`_recover_leftovers`): a job stays `running` when its file row is gone or its paths fail validation. Cancel only sets a flag, and retry returns 409. No route can clear the job.
- `miramedia/encode/commit.py` (`_restore_after_failed_publish`) and `miramedia/encode/worker.py`: when the restore after a failed publication fails, the job becomes `failed`. Startup recovery reads only `running` and `completed` jobs, so no code uses the backup and the manifest again. The library name can then hold the new output with the old metadata, and the original can exist only as the hidden backup.
- `miramedia/encode/commit.py` (`_restore_published_file`): a restore is not safe to repeat at two points. With a changed name, a crash after the backup is gone and before the output is deleted makes the next recovery fail with `Encode recovery destination has no source backup`. With the same name, a crash after the library file is deleted and before the backup is renamed leaves no current source, so `_recover_leftovers` skips the job. The original then exists only as the hidden backup. The job stays `running` in both cases.
- `miramedia/encode/preview_repository.py`: the preview code catches only `DBAPIError`. A refused PostgreSQL connection raises `OSError`, and a pool timeout raises the SQLAlchemy `TimeoutError`. The route then returns 500, not the intended 503.
- `miramedia/encode/config.py`: equal window start and end values are valid, but the window is then never open.

Conflicts between the docs or UI and the code:

- The docs say "local time" and the settings page says "server time zone". `in_schedule_window` uses UTC when `[misc] timezone` is empty or invalid.
- The Encodes page has a place for the remaining time. No code writes `eta_seconds`, so the page always shows a dash.
- The docstring in `miramedia/scheduler_tasks/encode.py` names Taskiq. The task runs on DBOS.

Limits:

- Embedded subtitles are not kept. HDR is not tone-mapped. AAC audio is always stereo.
- The error output of `ffmpeg` is discarded, so the job error has only the exit code.
- Verification does not check that the output matches the target policy.
- The cron expression cannot give an interval longer than one day. `scan_interval_hours` has no upper limit.
- `encode_job` rows have no retention rule.
- A preview changes no media file, but its source lookup can update or delete a `media_file_inventory` row (`miramedia/media_inventory.py`, `find_inventory_path`).
- A preview time budget cannot stop a probe that hangs. A blocked disk call can also block recovery without a limit.

## Future direction

| ID | Item | Status | Source |
|---|---|---|---|
| FUT-ENC-01 | Add file facts to the preview. Detect hard links, so the user knows when a replacement does not free space. Probe embedded subtitle streams, so the user knows what an encode would drop. The preview must stay read-only and keep its file and time bounds. Open decision: whether the facts are worth the extra file reads. | Candidate | Design 578 (local plan), remaining slice |
| FUT-ENC-02 | Export a stored preview report as CSV. The export must use stored facts and must not contain file paths. | Planned | Design 578 (local plan), remaining slice |
| FUT-ENC-03 | Support a second encode backend. MiraMedia keeps the queue, policy, verification, and publication. The backend only makes the output. The UI must not show a backend until it works. Open decision: which engine, if any. | Candidate | Plan 519 (local plan) and the backend interface in the code |
| FUT-ENC-04 | Set a deadline for disk calls on a dead network mount. Recovery must not release the title lock while a disk step can still change files. This needs its own design. | Candidate | Plans 646, 680, and 701 (local plans) |
| FUT-ENC-05 | Stop repeated encodes of the same unchanged file. Record the source identity and policy of a finished attempt, and skip the file until one of them changes. | Proposal | Defects in "Known gaps" |

## Open questions

- Should a file without audio match every audio target?
- Must verification fail when `ffprobe` cannot read the output?
- How does an operator clear a job that recovery left in `running`?
- How long should finished encode jobs stay in the database?
