import { describe, expect, it } from "vitest";

import {
  COMPARE_COPY,
  compareStoredPreviewReports,
  comparisonSentences,
  headerConsistencyStamp,
  type ComparePreviewHeader,
  type ComparePreviewItem,
  type ComparePreviewSide,
  type StoredPreviewComparison,
} from "@/lib/encode-preview-compare";

const FIXTURES = {
  headers: {
    left_base: {
      preview_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      owner_user_id: "11111111-1111-4111-8111-111111111111",
      kind: null,
      limit_files: 2000,
      time_budget_seconds: 1800,
      created_at: "2026-10-16T12:00:00Z",
      queued_at: "2026-10-16T12:00:00Z",
      started_at: "2026-10-16T12:00:01Z",
      finished_at: "2026-10-16T12:05:00Z",
      retain_until: "2026-10-17T12:05:00Z",
      expired_at: null,
      policy: {
        target_video_codec: "h264",
        target_audio_codec: "aac",
        target_container: "mp4",
        max_height: 1080,
        reencode_hdr: false,
        max_concurrent: 1,
        window_start: "",
        window_end: "",
        scan_interval_hours: 24,
        replace_only_if_smaller: false,
        crf: 20,
        preset: "medium",
      },
      wrapper_status: null,
      engine_status: "completed",
      cancel_state: "none",
      terminal: true,
      processed_count: 0,
      counts: {
        matches: 0,
        skipped_hdr: 0,
        would_encode: 0,
        probe_failed: 0,
        source_missing: 0,
      },
      counts_complete: true,
      truncated: false,
      truncation_reason: null,
      caveats: [
        "may_be_stale",
        "embedded_subtitles_unknown",
        "audio_channels_unknown",
        "hardlink_not_detected",
        "embedded_subtitles_not_preserved",
      ],
      failure_reason: null,
      failure_class: null,
      schema_version: 1,
    },
    right_base: {
      preview_id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      owner_user_id: "11111111-1111-4111-8111-111111111111",
      kind: null,
      limit_files: 2000,
      time_budget_seconds: 1800,
      created_at: "2026-10-16T13:00:00Z",
      queued_at: "2026-10-16T13:00:00Z",
      started_at: "2026-10-16T13:00:01Z",
      finished_at: "2026-10-16T13:05:00Z",
      retain_until: "2026-10-17T12:05:00Z",
      expired_at: null,
      policy: {
        target_video_codec: "h264",
        target_audio_codec: "aac",
        target_container: "mp4",
        max_height: 1080,
        reencode_hdr: false,
        max_concurrent: 1,
        window_start: "",
        window_end: "",
        scan_interval_hours: 24,
        replace_only_if_smaller: false,
        crf: 20,
        preset: "medium",
      },
      wrapper_status: null,
      engine_status: "completed",
      cancel_state: "none",
      terminal: true,
      processed_count: 0,
      counts: {
        matches: 0,
        skipped_hdr: 0,
        would_encode: 0,
        probe_failed: 0,
        source_missing: 0,
      },
      counts_complete: true,
      truncated: false,
      truncation_reason: null,
      caveats: [
        "may_be_stale",
        "embedded_subtitles_unknown",
        "audio_channels_unknown",
        "hardlink_not_detected",
        "embedded_subtitles_not_preserved",
      ],
      failure_reason: null,
      failure_class: null,
      schema_version: 1,
    },
  },
  items: {
    movie_a: {
      kind: "movie",
      file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "h264",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
    movie_b: {
      kind: "movie",
      file_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "h264",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
    episode_a: {
      kind: "episode",
      file_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "h264",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
    movie_a_would: {
      kind: "movie",
      file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      disposition: "would_encode",
      mismatch_reason: "codec",
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "hevc",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: {
        video_codec: "h264",
        downscale: false,
        audio: "reencode_all_mapped_audio_to_aac_stereo",
        container: "mp4",
        embedded_subtitles_preserved: false,
      },
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
    movie_a_probe_fail: {
      kind: "movie",
      file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      disposition: "probe_failed",
      mismatch_reason: null,
      source_size_bytes: null,
      hardlink_count: null,
      embedded_subtitles: null,
      probed: null,
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: "OSError",
    },
    movie_b_null_probe: {
      kind: "movie",
      file_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: null,
      hardlink_count: null,
      embedded_subtitles: null,
      probed: null,
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
    movie_a_reordered_caveats: {
      kind: "movie",
      file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "h264",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: null,
      caveats: ["hardlink_not_detected", "audio_channels_unknown", "embedded_subtitles_unknown"],
      error_class: null,
    },
    bad_id: {
      kind: "movie",
      file_id: "not-a-uuid",
      disposition: "matches",
      mismatch_reason: null,
      source_size_bytes: 100,
      hardlink_count: 1,
      embedded_subtitles: 0,
      probed: {
        video_codec: "h264",
        audio_codec: "aac",
        container: "mp4",
        height: 720,
        hdr: false,
        source: "mediainfo",
      },
      track_changes: null,
      caveats: ["embedded_subtitles_unknown", "audio_channels_unknown", "hardlink_not_detected"],
      error_class: null,
    },
  },
  cases: [
    {
      id: "stored_rows_complete_same_policy_changed_facts",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a_would"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 1,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_differ",
            field_diffs: [
              {
                path: "disposition",
                left: "matches",
                right: "would_encode",
              },
              {
                path: "mismatch_reason",
                left: null,
                right: "codec",
              },
              {
                path: "probed.video_codec",
                left: "h264",
                right: "hevc",
              },
              {
                path: "track_changes",
                left: null,
                right: {
                  video_codec: "h264",
                  downscale: false,
                  audio: "reencode_all_mapped_audio_to_aac_stereo",
                  container: "mp4",
                  embedded_subtitles_preserved: false,
                },
              },
            ],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: true,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_changed_shared_identity",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a", "movie_b"],
        },
        right: {
          header: "right_base",
          items: ["movie_a_would"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 1,
          observed_only_on_left: 1,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_differ",
            field_diffs: [
              {
                path: "disposition",
                left: "matches",
                right: "would_encode",
              },
              {
                path: "mismatch_reason",
                left: null,
                right: "codec",
              },
              {
                path: "probed.video_codec",
                left: "h264",
                right: "hevc",
              },
              {
                path: "track_changes",
                left: null,
                right: {
                  video_codec: "h264",
                  downscale: false,
                  audio: "reencode_all_mapped_audio_to_aac_stereo",
                  container: "mp4",
                  embedded_subtitles_preserved: false,
                },
              },
            ],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "movie",
              file_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            },
            class: "observed_only_on_left",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [
          "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        ],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: true,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_changed_policy_same_facts",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
          header_overrides: {
            policy: {
              max_height: 720,
            },
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: ["error_class", "mismatch_reason", "track_changes"],
            stored_size_equal: true,
          },
        ],
        rows_included: true,
        policy_fields_equal: false,
        policy_field_diffs: [
          {
            path: "max_height",
            left: 1080,
            right: 720,
          },
        ],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: true,
          facts_mixed: false,
          policy_differs_facts_equal: true,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_partial_overlap",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a", "movie_b"],
        },
        right: {
          header: "right_base",
          items: ["movie_b", "episode_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 1,
          observed_only_on_right: 1,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "observed_only_on_left",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "episode",
              file_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            },
            class: "observed_only_on_right",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "movie",
              file_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: ["error_class", "mismatch_reason", "track_changes"],
            stored_size_equal: true,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [
          "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
          "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
        ],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: true,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_two_truncated",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            truncated: true,
            truncation_reason: "file_cap",
            limit_files: 1,
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
          header_overrides: {
            truncated: true,
            truncation_reason: "file_cap",
            limit_files: 1,
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: ["error_class", "mismatch_reason", "track_changes"],
            stored_size_equal: true,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: true,
            reason: "file_cap",
          },
          right: {
            truncated: true,
            reason: "file_cap",
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: true,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_disjoint",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["episode_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 1,
          observed_only_on_right: 1,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "observed_only_on_left",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "episode",
              file_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            },
            class: "observed_only_on_right",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [
          "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        ],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: true,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_size_equal_not_content",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a_reordered_caveats"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: ["error_class", "mismatch_reason", "track_changes"],
            stored_size_equal: true,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: true,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_null_probe_facts",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a_probe_fail", "movie_b_null_probe"],
        },
        right: {
          header: "right_base",
          items: ["movie_a_probe_fail", "movie_b"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 1,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            },
            class: "stored_facts_differ",
            field_diffs: [
              {
                path: "source_size_bytes",
                left: null,
                right: 100,
              },
              { path: "hardlink_count", left: null, right: 1 },
              { path: "embedded_subtitles", left: null, right: 0 },
              {
                path: "probed",
                left: null,
                right: {
                  video_codec: "h264",
                  audio_codec: "aac",
                  container: "mp4",
                  height: 720,
                  hdr: false,
                  source: "mediainfo",
                },
              },
            ],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: [
              "embedded_subtitles",
              "hardlink_count",
              "mismatch_reason",
              "probed",
              "source_size_bytes",
              "track_changes",
            ],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [
          "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
          "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        ],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: true,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: true,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_duplicate_identity",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a", "movie_a_would"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 1,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "duplicate_identity",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_empty_cancelled",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: [],
          header_overrides: {
            engine_status: "cancelled",
            cancel_state: "terminal",
          },
        },
        right: {
          header: "right_base",
          items: [],
          header_overrides: {
            engine_status: "cancelled",
            cancel_state: "terminal",
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: true,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_scope_flags",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            kind: "movie",
            limit_files: 10,
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 1,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "stored_facts_equal",
            field_diffs: [],
            matched_unknown_paths: ["error_class", "mismatch_reason", "track_changes"],
            stored_size_equal: true,
          },
        ],
        rows_included: true,
        policy_fields_equal: true,
        policy_field_diffs: [],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: true,
        run_bounds_differ: true,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: true,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_policy_differs_empty",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: [],
          header_overrides: {
            engine_status: "cancelled",
            cancel_state: "terminal",
          },
        },
        right: {
          header: "right_base",
          items: [],
          header_overrides: {
            engine_status: "cancelled",
            cancel_state: "terminal",
            policy: {
              max_height: 720,
            },
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [],
        rows_included: true,
        policy_fields_equal: false,
        policy_field_diffs: [
          {
            path: "max_height",
            left: 1080,
            right: 720,
          },
        ],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: true,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: true,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_policy_differs_disjoint",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["episode_a"],
          header_overrides: {
            policy: {
              max_height: 720,
            },
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 1,
          observed_only_on_right: 1,
          stored_facts_equal: 0,
          duplicate_identity: 0,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "observed_only_on_left",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
          {
            identity: {
              kind: "episode",
              file_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
            },
            class: "observed_only_on_right",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: false,
        policy_field_diffs: [
          {
            path: "max_height",
            left: 1080,
            right: 720,
          },
        ],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: [
          "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
          "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
        ],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: true,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: true,
          policy_differs_ambiguous_pairs: false,
          tallies_known: true,
        },
      },
    },
    {
      id: "stored_rows_complete_policy_differs_duplicate_only",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a", "movie_a_would"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
          header_overrides: {
            policy: {
              max_height: 720,
            },
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "stored_rows_complete",
        reason: null,
        tallies: {
          stored_facts_differ: 0,
          observed_only_on_left: 0,
          observed_only_on_right: 0,
          stored_facts_equal: 0,
          duplicate_identity: 1,
        },
        rows: [
          {
            identity: {
              kind: "movie",
              file_id: "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            },
            class: "duplicate_identity",
            field_diffs: [],
            matched_unknown_paths: [],
            stored_size_equal: false,
          },
        ],
        rows_included: true,
        policy_fields_equal: false,
        policy_field_diffs: [
          {
            path: "max_height",
            left: 1080,
            right: 720,
          },
        ],
        truncation: {
          left: {
            truncated: false,
            reason: null,
          },
          right: {
            truncated: false,
            reason: null,
          },
          included_in_tallies: false,
        },
        kind_filter_differs: false,
        run_bounds_differ: false,
        stale_caveat_in_tallies: false,
        file_ids_in_result: ["cccccccc-cccc-4ccc-8ccc-cccccccccccc"],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: true,
          tallies_known: true,
        },
      },
    },
    {
      id: "unavailable_expired",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            wrapper_status: "expired",
            expired_at: "2026-10-17T12:30:00Z",
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "expired",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "unavailable_unknown_identity",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["bad_id"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "unknown_identity",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "unavailable_counts_mismatch",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            counts: {
              matches: 0,
              skipped_hdr: 0,
              would_encode: 0,
              probe_failed: 0,
              source_missing: 0,
            },
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "counts_mismatch",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "unavailable_over_budget",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: [],
          header_overrides: {
            processed_count: 2001,
          },
          reported_total: 2001,
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "over_budget",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "unavailable_page_mismatch",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          reported_total: 2,
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "page_mismatch",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "unavailable_validation_failed",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            policy: {
              unexpected: true,
            },
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "unavailable",
        reason: "validation_failed",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "incompatible_version",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
          header_overrides: {
            schema_version: 2,
            policy: {
              max_height: 720,
            },
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "incompatible_version",
        reason: "schema_version",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "owner_denied",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
          header_overrides: {
            owner_user_id: "22222222-2222-4222-8222-222222222222",
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "owner_denied",
        reason: "owner_mismatch",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "incomplete_partial_pages",
      input: {
        items_complete: false,
        left: {
          header: "left_base",
          items: ["movie_a"],
          reported_total: 2,
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "incomplete",
        reason: "pages_remaining",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "not_comparable_running",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            wrapper_status: "running",
            engine_status: null,
            terminal: false,
            counts_complete: false,
            cancel_state: "acknowledged",
            finished_at: null,
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "not_comparable",
        reason: "not_finished",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "not_comparable_failed",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            wrapper_status: "failed",
            engine_status: null,
            counts_complete: false,
            failure_reason: "worker_error",
            failure_class: "RuntimeError",
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "not_comparable",
        reason: "failed",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "not_comparable_same_report",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
        },
        right: {
          header: "right_base",
          items: ["movie_a_would"],
          header_overrides: {
            preview_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
          },
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "not_comparable",
        reason: "same_report",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "not_comparable_policy_missing",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            policy: null,
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "not_comparable",
        reason: "policy_missing",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
    {
      id: "not_comparable_counts_incomplete",
      input: {
        items_complete: true,
        left: {
          header: "left_base",
          items: ["movie_a"],
          header_overrides: {
            counts_complete: false,
          },
        },
        right: {
          header: "right_base",
          items: ["movie_a"],
        },
      },
      expect: {
        library_coverage: "not_claimed",
        content_unchanged: false,
        predicted_output_savings: null,
        policy_caused_item_difference: false,
        outcome: "not_comparable",
        reason: "counts_incomplete",
        tallies: null,
        rows: [],
        rows_included: false,
        policy_fields_equal: null,
        policy_field_diffs: null,
        truncation: null,
        kind_filter_differs: null,
        run_bounds_differ: null,
        stale_caveat_in_tallies: null,
        file_ids_in_result: [],
        pure_function_called: true,
        shows_response_body: false,
        display: {
          zero_shared_identities: false,
          empty_stored_rows: false,
          facts_equal: false,
          facts_mixed: false,
          policy_differs_facts_equal: false,
          policy_and_facts_differ: false,
          policy_equal_facts_differ: false,
          policy_differs_no_paired_row: false,
          policy_differs_ambiguous_pairs: false,
          tallies_known: false,
        },
        tallies_before_validation: null,
      },
    },
  ],
} as unknown as {
  headers: { left_base: ComparePreviewHeader; right_base: ComparePreviewHeader };
  items: Record<string, ComparePreviewItem>;
  cases: Array<{
    id: string;
    input: {
      items_complete: boolean;
      left: SideInput;
      right: SideInput;
    };
    expect: Expectation;
  }>;
};

type SideInput = {
  header: "left_base" | "right_base";
  items: string[];
  header_overrides?: Record<string, unknown>;
  reported_total?: number;
};

type Expectation = {
  outcome: StoredPreviewComparison["outcome"];
  reason: StoredPreviewComparison["reason"];
  tallies: StoredPreviewComparison["tallies"];
  rows: StoredPreviewComparison["rows"];
  rows_included: boolean;
  policy_fields_equal: boolean | null;
  policy_field_diffs: StoredPreviewComparison["policy_field_diffs"];
  truncation: StoredPreviewComparison["truncation"];
  kind_filter_differs: boolean | null;
  run_bounds_differ: boolean | null;
  stale_caveat_in_tallies: boolean | null;
  file_ids_in_result: string[];
  display: StoredPreviewComparison["display"];
  library_coverage: "not_claimed";
  content_unchanged: false;
  predicted_output_savings: null;
  policy_caused_item_difference: false;
  shows_response_body: false;
};

const COUNT_KEYS = [
  "matches",
  "skipped_hdr",
  "would_encode",
  "probe_failed",
  "source_missing",
] as const;

function countItems(items: readonly ComparePreviewItem[]) {
  const counts = {
    matches: 0,
    skipped_hdr: 0,
    would_encode: 0,
    probe_failed: 0,
    source_missing: 0,
  };
  for (const item of items) {
    const key = item.disposition;
    if (
      key === "matches" ||
      key === "skipped_hdr" ||
      key === "would_encode" ||
      key === "probe_failed" ||
      key === "source_missing"
    ) {
      counts[key] += 1;
    }
  }
  return counts;
}

function resolveSide(spec: SideInput): ComparePreviewSide {
  const header = structuredClone(FIXTURES.headers[spec.header]) as ComparePreviewHeader & {
    [key: string]: unknown;
  };
  const overrides = spec.header_overrides ?? {};
  if (Object.prototype.hasOwnProperty.call(overrides, "policy")) {
    const policy = overrides.policy;
    if (policy && typeof policy === "object") {
      const base = header.policy;
      header.policy = {
        ...(base && typeof base === "object" ? base : {}),
        ...(policy as Record<string, unknown>),
      };
    } else {
      header.policy = null;
    }
  }
  for (const [key, value] of Object.entries(overrides)) {
    if (key === "policy") continue;
    header[key] = value;
  }
  const items = spec.items.map((id) => structuredClone(FIXTURES.items[id]));
  if (!Object.prototype.hasOwnProperty.call(overrides, "counts")) {
    header.counts = countItems(items);
  }
  if (!Object.prototype.hasOwnProperty.call(overrides, "processed_count")) {
    header.processed_count = items.length;
  }
  return {
    header,
    items,
    reportedTotal: spec.reported_total ?? items.length,
  };
}

function fileIds(spec: SideInput): string[] {
  return spec.items.map((id) => FIXTURES.items[id].file_id);
}

describe("compareStoredPreviewReports", () => {
  for (const entry of FIXTURES.cases) {
    it(entry.id, () => {
      const left = resolveSide(entry.input.left);
      const right = resolveSide(entry.input.right);
      const result = compareStoredPreviewReports({
        itemsComplete: entry.input.items_complete,
        left,
        right,
      });
      const expected = entry.expect;
      expect(result.outcome).toBe(expected.outcome);
      expect(result.reason).toBe(expected.reason);
      expect(result.tallies).toEqual(expected.tallies);
      expect(result.rows).toEqual(expected.rows);
      expect(result.rows_included).toBe(expected.rows_included);
      expect(result.policy_fields_equal).toBe(expected.policy_fields_equal);
      expect(result.policy_field_diffs).toEqual(expected.policy_field_diffs);
      expect(result.truncation).toEqual(expected.truncation);
      expect(result.kind_filter_differs).toBe(expected.kind_filter_differs);
      expect(result.run_bounds_differ).toBe(expected.run_bounds_differ);
      expect(result.stale_caveat_in_tallies).toBe(expected.stale_caveat_in_tallies);
      expect(result.file_ids_in_result).toEqual(expected.file_ids_in_result);
      expect(result.display).toEqual(expected.display);
      expect(result.library_coverage).toBe("not_claimed");
      expect(result.content_unchanged).toBe(false);
      expect(result.predicted_output_savings).toBeNull();
      expect(result.policy_caused_item_difference).toBe(false);
      expect(result.shows_response_body).toBe(false);
      if (!expected.rows_included) {
        const encoded = JSON.stringify(result);
        for (const fileId of [...fileIds(entry.input.left), ...fileIds(entry.input.right)]) {
          expect(encoded).not.toContain(fileId);
        }
        expect(result.rows).toEqual([]);
        expect(result.tallies).toBeNull();
      }
      const sentences = comparisonSentences(
        result,
        result.outcome === "stored_rows_complete"
          ? { leftCounts: left.header.counts, rightCounts: right.header.counts, staleLabels: [] }
          : null,
      );
      expect(sentences[0]).toBe(COMPARE_COPY[result.outcome]);
      if (result.outcome !== "stored_rows_complete") {
        expect(sentences).toEqual([COMPARE_COPY[result.outcome]]);
        expect(sentences.join(" ")).not.toMatch(/\d/);
      } else {
        const truncated = Boolean(
          result.truncation?.left.truncated || result.truncation?.right.truncated,
        );
        expect(sentences).toContain(
          truncated ? COMPARE_COPY.truncation : COMPARE_COPY.not_truncated_still_not_same_library,
        );
        expect(sentences).not.toContain(
          truncated ? COMPARE_COPY.not_truncated_still_not_same_library : COMPARE_COPY.truncation,
        );
        expect(sentences).toContain(COMPARE_COPY.counts_are_not_a_diff);
        for (const key of COUNT_KEYS) {
          expect(
            sentences.some((sentence) => sentence.includes(`${key} ${left.header.counts[key]}`)),
          ).toBe(true);
        }
        assertFlag(sentences, result.display.empty_stored_rows, COMPARE_COPY.empty_stored_rows);
        assertFlag(
          sentences,
          result.display.zero_shared_identities,
          COMPARE_COPY.zero_shared_identities,
        );
        assertFlag(sentences, result.kind_filter_differs === true, COMPARE_COPY.kind_filter);
        assertFlag(sentences, result.run_bounds_differ === true, COMPARE_COPY.run_bounds);
        assertFlag(
          sentences,
          result.display.policy_equal_facts_differ,
          COMPARE_COPY.policy_equal_facts_differ,
        );
        assertFlag(
          sentences,
          result.display.policy_and_facts_differ,
          COMPARE_COPY.policy_and_facts_differ,
        );
        assertFlag(
          sentences,
          result.display.policy_differs_facts_equal,
          COMPARE_COPY.policy_differs_facts_equal,
        );
        assertFlag(
          sentences,
          result.display.policy_differs_no_paired_row,
          COMPARE_COPY.policy_differs_no_paired_row,
        );
        assertFlag(
          sentences,
          result.display.policy_differs_ambiguous_pairs,
          COMPARE_COPY.policy_differs_ambiguous_pairs,
        );
        assertFlag(sentences, result.display.facts_equal, COMPARE_COPY.facts_equal);
        assertFlag(sentences, result.display.facts_equal, COMPARE_COPY.size_is_not_content);
        assertFlag(sentences, result.display.facts_mixed, COMPARE_COPY.facts_mixed);
      }
    });
  }

  it("uses one header stamp for different key order and a new stamp for a policy change", () => {
    const left = structuredClone(FIXTURES.headers.left_base);
    const reversed: Record<string, unknown> = {};
    for (const key of Object.keys(left).reverse()) reversed[key] = left[key as keyof typeof left];
    const reversedPolicy: Record<string, unknown> = {};
    const policy = left.policy;
    if (policy && typeof policy === "object") {
      for (const key of Object.keys(policy).reverse()) {
        reversedPolicy[key] = policy[key as keyof typeof policy];
      }
      reversed.policy = reversedPolicy;
    }
    const reversedCaveats = [...left.caveats].reverse();
    reversed.caveats = reversedCaveats;
    expect(headerConsistencyStamp(reversed as ComparePreviewHeader)).toBe(
      headerConsistencyStamp(left),
    );
    const changed = structuredClone(left);
    if (changed.policy && typeof changed.policy === "object") {
      changed.policy = { ...changed.policy, max_height: 720 };
    }
    expect(headerConsistencyStamp(changed)).not.toBe(headerConsistencyStamp(left));
    expect(headerConsistencyStamp(left).includes(" ")).toBe(false);
  });

  it("names a stale caveat without adding it to the tallies", () => {
    const entry = FIXTURES.cases.find((item) => item.id === "stored_rows_complete_two_truncated");
    if (!entry) throw new Error("missing truncated case");
    const left = resolveSide(entry.input.left);
    const right = resolveSide(entry.input.right);
    const result = compareStoredPreviewReports({ itemsComplete: true, left, right });
    const stale = "Report may be stale relative to live library state.";
    const sentences = comparisonSentences(result, {
      leftCounts: left.header.counts,
      rightCounts: right.header.counts,
      staleLabels: [stale, stale],
    });
    expect(sentences.filter((sentence) => sentence === stale)).toHaveLength(2);
    expect(sentences).toContain(COMPARE_COPY.stale_not_a_count);
    expect(result.stale_caveat_in_tallies).toBe(false);
    expect(result.tallies?.stored_facts_equal).toBe(1);
  });
});

function assertFlag(sentences: string[], enabled: boolean, sentence: string) {
  if (enabled) expect(sentences).toContain(sentence);
  else expect(sentences).not.toContain(sentence);
}
