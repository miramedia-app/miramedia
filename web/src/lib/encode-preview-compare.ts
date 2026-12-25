import type {
  EncodePreviewHeader,
  PreflightCounts,
  PreflightItem,
  PreflightPolicy,
} from "@/lib/api/gen/models";

export const COMPARE_LIMITS = {
  maxItemsPerReport: 2000,
  itemFetchLimit: 200,
  maxItemPagesPerReport: 10,
  displayPageSize: 50,
  listLimit: 20,
  maxListPages: 2,
  maxAttempts: 2,
  maxInFlightItemRequests: 2,
  maxHttpCalls: 50,
} as const;

export const POLICY_KEYS = [
  "target_video_codec",
  "target_audio_codec",
  "target_container",
  "max_height",
  "reencode_hdr",
  "max_concurrent",
  "window_start",
  "window_end",
  "scan_interval_hours",
  "replace_only_if_smaller",
  "crf",
  "preset",
] as const;

const POLICY_STRINGS = [
  "target_video_codec",
  "target_audio_codec",
  "target_container",
  "window_start",
  "window_end",
  "preset",
] as const;

const POLICY_INTEGERS = ["max_height", "max_concurrent", "scan_interval_hours", "crf"] as const;

const POLICY_BOOLEANS = ["reencode_hdr", "replace_only_if_smaller"] as const;

const COUNT_KEYS = [
  "matches",
  "skipped_hdr",
  "would_encode",
  "probe_failed",
  "source_missing",
] as const;

const HEADER_FIELDS = [
  "preview_id",
  "owner_user_id",
  "kind",
  "limit_files",
  "time_budget_seconds",
  "created_at",
  "queued_at",
  "started_at",
  "finished_at",
  "retain_until",
  "expired_at",
  "policy",
  "wrapper_status",
  "engine_status",
  "cancel_state",
  "terminal",
  "processed_count",
  "counts",
  "counts_complete",
  "truncated",
  "truncation_reason",
  "caveats",
  "failure_reason",
  "failure_class",
  "schema_version",
] as const;

const PROBE_CHILDREN = [
  "video_codec",
  "audio_codec",
  "container",
  "height",
  "hdr",
  "source",
] as const;

const TRACK_CHILDREN = [
  "video_codec",
  "downscale",
  "audio",
  "container",
  "embedded_subtitles_preserved",
] as const;

const FILE_ID_PATTERN =
  /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;

const ROW_CLASS_ORDER = {
  duplicate_identity: 0,
  stored_facts_differ: 1,
  observed_only_on_left: 2,
  observed_only_on_right: 3,
  stored_facts_equal: 4,
} as const;

const KIND_ORDER = { movie: 0, episode: 1 } as const;

export const COMPARE_COPY = {
  always:
    "This view does not show that the library matches, that file content is unchanged, that bytes will be saved, or that a policy change caused a difference.",
  stored_rows_complete:
    "Stored rows from both reports were read. This is not library coverage and not a prediction of output size.",
  incomplete: "The comparison is incomplete. Difference counts are unknown.",
  unavailable: "The comparison is unavailable. Difference counts are unknown.",
  incompatible_version: "The reports do not use the same supported schema. They were not compared.",
  not_comparable:
    "These reports are outside the finished-report comparison. Difference counts are unknown.",
  owner_denied: "The reports do not belong to the same owner. No rows are shown.",
  observed_only_on_left:
    "Observed only on the left report. This does not show that the file was added or deleted.",
  observed_only_on_right:
    "Observed only on the right report. This does not show that the file was added or deleted.",
  policy_and_facts_differ:
    "The frozen policy fields differ. The stored file facts differ. This view does not show a cause.",
  policy_equal_facts_differ:
    "The frozen policy fields match. The stored file facts differ. A policy match does not show that the inputs were the same.",
  policy_differs_facts_equal:
    "The frozen policy fields differ. The stored file facts match. This view does not show a cause.",
  policy_differs_no_paired_row:
    "The frozen policy fields differ. There is no single pair of stored rows. This view does not show that the file facts match.",
  policy_differs_ambiguous_pairs:
    "The frozen policy fields differ. A repeated identity makes the stored facts ambiguous. This view does not show that the facts match.",
  facts_equal:
    "The stored facts match, including stored unknowns. This is not a content match and not a saving.",
  facts_mixed:
    "Some paired rows match and some differ. This view does not show that the stored facts match.",
  size_is_not_content:
    "Stored source size is not file content. Equal size is not an unchanged file.",
  truncation:
    "One or both reports stopped early. The rows below are stored rows only. Files that were not evaluated are unknown.",
  not_truncated_still_not_same_library:
    "This report is not marked truncated. That does not show that both reports evaluated the same library.",
  stale_not_a_count: "This caveat is not a difference count.",
  counts_are_not_a_diff:
    "Each number below is that report's stored disposition total. It is not a difference and not an output size.",
  empty_stored_rows:
    "These finished reports stored no file rows. This is not an empty library and not an unchanged library.",
  zero_shared_identities:
    "No stored identity appears on both reports. This is not an unchanged library.",
  kind_filter: "The kind filters differ. This is not a cause of a file-row difference.",
  run_bounds: "The run bounds differ. This is not a cause of a file-row difference.",
  list_incomplete: "Some saved reports are not in this list.",
  duplicate_identity:
    "This identity is stored more than once on a report. The comparison does not choose a row.",
} as const;

export type CompareOutcome =
  | "stored_rows_complete"
  | "incomplete"
  | "unavailable"
  | "incompatible_version"
  | "not_comparable"
  | "owner_denied";

export type CompareReason =
  | "pages_remaining"
  | "cancelled"
  | "report_changed_retrying"
  | "expired"
  | "store_unavailable"
  | "report_not_visible"
  | "unknown_identity"
  | "report_changed"
  | "counts_mismatch"
  | "over_budget"
  | "page_mismatch"
  | "validation_failed"
  | "schema_version"
  | "not_finished"
  | "failed"
  | "same_report"
  | "policy_missing"
  | "counts_incomplete"
  | "owner_mismatch"
  | null;

export type CompareRowClass = keyof typeof ROW_CLASS_ORDER;

export type CompareJson =
  | null
  | string
  | number
  | boolean
  | CompareJson[]
  | { [key: string]: CompareJson };

export type CompareFieldDiff = {
  path: string;
  left: CompareJson;
  right: CompareJson;
};

export type CompareTallies = {
  stored_facts_differ: number;
  observed_only_on_left: number;
  observed_only_on_right: number;
  stored_facts_equal: number;
  duplicate_identity: number;
};

export type CompareDisplay = {
  zero_shared_identities: boolean;
  empty_stored_rows: boolean;
  facts_equal: boolean;
  facts_mixed: boolean;
  policy_differs_facts_equal: boolean;
  policy_and_facts_differ: boolean;
  policy_equal_facts_differ: boolean;
  policy_differs_no_paired_row: boolean;
  policy_differs_ambiguous_pairs: boolean;
  tallies_known: boolean;
};

export type CompareTruncation = {
  left: { truncated: boolean; reason: EncodePreviewHeader["truncation_reason"] };
  right: { truncated: boolean; reason: EncodePreviewHeader["truncation_reason"] };
  included_in_tallies: false;
};

export type ComparePreviewHeader = Omit<
  EncodePreviewHeader,
  "schema_version" | "policy" | "caveats"
> & {
  schema_version: number;
  policy: PreflightPolicy | { [key: string]: unknown } | null;
  caveats: readonly string[];
};

export type ComparePreviewItem = Omit<PreflightItem, "kind" | "disposition" | "caveats"> & {
  kind: string;
  disposition: string;
  caveats?: readonly string[] | null;
};

export type ComparePreviewSide = {
  header: ComparePreviewHeader;
  items: readonly ComparePreviewItem[];
  reportedTotal: number;
};

export type CompareRow = {
  identity: { kind: "movie" | "episode"; file_id: string };
  class: CompareRowClass;
  field_diffs: CompareFieldDiff[];
  matched_unknown_paths: string[];
  stored_size_equal: boolean;
};

export type StoredPreviewComparison = {
  library_coverage: "not_claimed";
  content_unchanged: false;
  predicted_output_savings: null;
  policy_caused_item_difference: false;
  outcome: CompareOutcome;
  reason: CompareReason;
  tallies: CompareTallies | null;
  rows: CompareRow[];
  rows_included: boolean;
  policy_fields_equal: boolean | null;
  policy_field_diffs: CompareFieldDiff[] | null;
  truncation: CompareTruncation | null;
  kind_filter_differs: boolean | null;
  run_bounds_differ: boolean | null;
  stale_caveat_in_tallies: boolean | null;
  file_ids_in_result: string[];
  shows_response_body: false;
  display: CompareDisplay;
};

const HIDDEN_DISPLAY: CompareDisplay = {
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
};

function fixedClaims(): Pick<
  StoredPreviewComparison,
  | "library_coverage"
  | "content_unchanged"
  | "predicted_output_savings"
  | "policy_caused_item_difference"
  | "shows_response_body"
> {
  return {
    library_coverage: "not_claimed",
    content_unchanged: false,
    predicted_output_savings: null,
    policy_caused_item_difference: false,
    shows_response_body: false,
  };
}

export function blockedStoredComparison(
  outcome: Exclude<CompareOutcome, "stored_rows_complete">,
  reason: Exclude<CompareReason, null>,
): StoredPreviewComparison {
  return {
    ...fixedClaims(),
    outcome,
    reason,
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
    display: HIDDEN_DISPLAY,
  };
}

function isRecord(value: unknown): value is { [key: string]: unknown } {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value);
}

function policyShapeOk(policy: unknown): policy is PreflightPolicy {
  if (!isRecord(policy)) return false;
  const keys = Object.keys(policy);
  if (keys.length !== POLICY_KEYS.length) return false;
  for (const key of POLICY_KEYS) {
    if (!Object.prototype.hasOwnProperty.call(policy, key)) return false;
  }
  for (const key of POLICY_STRINGS) {
    if (typeof policy[key] !== "string") return false;
  }
  for (const key of POLICY_INTEGERS) {
    if (!isInteger(policy[key])) return false;
  }
  for (const key of POLICY_BOOLEANS) {
    if (typeof policy[key] !== "boolean") return false;
  }
  return true;
}

function isExpired(header: ComparePreviewHeader): boolean {
  return header.wrapper_status === "expired" || header.expired_at != null;
}

function engineGate(
  header: ComparePreviewHeader,
): { outcome: "not_comparable" | "unavailable"; reason: Exclude<CompareReason, null> } | null {
  if (
    header.terminal !== true ||
    header.wrapper_status === "queued" ||
    header.wrapper_status === "running"
  ) {
    return { outcome: "not_comparable", reason: "not_finished" };
  }
  if (
    header.wrapper_status === "failed" ||
    header.failure_reason != null ||
    header.failure_class != null
  ) {
    return { outcome: "not_comparable", reason: "failed" };
  }
  if (header.engine_status !== "completed" && header.engine_status !== "cancelled") {
    return { outcome: "not_comparable", reason: "not_finished" };
  }
  if (header.wrapper_status != null) {
    return { outcome: "not_comparable", reason: "not_finished" };
  }
  if (header.policy == null) {
    return { outcome: "not_comparable", reason: "policy_missing" };
  }
  if (!policyShapeOk(header.policy)) {
    return { outcome: "unavailable", reason: "validation_failed" };
  }
  if (header.counts_complete !== true) {
    return { outcome: "not_comparable", reason: "counts_incomplete" };
  }
  return null;
}

export function previewReportSelectable(header: ComparePreviewHeader): boolean {
  if (header.schema_version !== 1) return false;
  if (isExpired(header)) return false;
  return engineGate(header) === null;
}

export function previewStatusLabel(header: ComparePreviewHeader): string {
  if (header.wrapper_status === "expired" || header.expired_at != null) return "Expired";
  if (header.wrapper_status === "failed") return "Failed";
  if (header.wrapper_status === "queued") return "Queued";
  if (header.wrapper_status === "running") return "Running";
  if (header.engine_status === "completed") return "Completed";
  if (header.engine_status === "cancelled") return "Cancelled";
  return "Unknown";
}

export function changedReportComparison(header: ComparePreviewHeader): StoredPreviewComparison {
  if (header.schema_version !== 1) {
    return blockedStoredComparison("incompatible_version", "schema_version");
  }
  if (isExpired(header)) return blockedStoredComparison("unavailable", "expired");
  const gate = engineGate(header);
  if (gate) return blockedStoredComparison(gate.outcome, gate.reason);
  return blockedStoredComparison("unavailable", "report_changed");
}

export function storedPreviewHeaderGate(
  left: ComparePreviewHeader,
  right: ComparePreviewHeader,
): StoredPreviewComparison | null {
  if (left.owner_user_id !== right.owner_user_id) {
    return blockedStoredComparison("owner_denied", "owner_mismatch");
  }
  if (left.preview_id === right.preview_id) {
    return blockedStoredComparison("not_comparable", "same_report");
  }
  if (left.schema_version !== 1 || right.schema_version !== 1) {
    return blockedStoredComparison("incompatible_version", "schema_version");
  }
  if (isExpired(left) || isExpired(right)) {
    return blockedStoredComparison("unavailable", "expired");
  }
  const leftGate = engineGate(left);
  if (leftGate) return blockedStoredComparison(leftGate.outcome, leftGate.reason);
  const rightGate = engineGate(right);
  if (rightGate) return blockedStoredComparison(rightGate.outcome, rightGate.reason);
  return null;
}

function countsMatch(header: ComparePreviewHeader, items: readonly ComparePreviewItem[]): boolean {
  const expected: PreflightCounts = {
    matches: 0,
    skipped_hdr: 0,
    would_encode: 0,
    probe_failed: 0,
    source_missing: 0,
  };
  for (const item of items) {
    if (
      item.disposition !== "matches" &&
      item.disposition !== "skipped_hdr" &&
      item.disposition !== "would_encode" &&
      item.disposition !== "probe_failed" &&
      item.disposition !== "source_missing"
    ) {
      return false;
    }
    expected[item.disposition] += 1;
  }
  return COUNT_KEYS.every((key) => header.counts[key] === expected[key]);
}

function identityOk(item: ComparePreviewItem): item is ComparePreviewItem & {
  kind: "movie" | "episode";
} {
  return (item.kind === "movie" || item.kind === "episode") && FILE_ID_PATTERN.test(item.file_id);
}

function overBudget(side: ComparePreviewSide): boolean {
  return (
    side.reportedTotal > COMPARE_LIMITS.maxItemsPerReport ||
    side.items.length > COMPARE_LIMITS.maxItemsPerReport ||
    side.header.processed_count > COMPARE_LIMITS.maxItemsPerReport
  );
}

function asJson(value: unknown): CompareJson {
  if (value == null) return null;
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return value;
  }
  if (Array.isArray(value)) return value.map((entry) => asJson(entry));
  if (isRecord(value)) {
    const out: { [key: string]: CompareJson } = {};
    for (const key of Object.keys(value)) out[key] = asJson(value[key]);
    return out;
  }
  return null;
}

function absent(value: unknown): unknown {
  return value === undefined ? null : value;
}

function sortedCaveats(list: readonly string[]): string[] {
  return [...list].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
}

function pushFact(
  diffs: CompareFieldDiff[],
  unknowns: string[],
  path: string,
  left: unknown,
  right: unknown,
) {
  const leftValue = absent(left);
  const rightValue = absent(right);
  if (leftValue == null && rightValue == null) {
    unknowns.push(path);
    return;
  }
  if (Object.is(leftValue, rightValue)) return;
  diffs.push({ path, left: asJson(leftValue), right: asJson(rightValue) });
}

function compareParent(
  diffs: CompareFieldDiff[],
  unknowns: string[],
  path: string,
  children: readonly string[],
  left: unknown,
  right: unknown,
) {
  const leftValue = absent(left);
  const rightValue = absent(right);
  if (isRecord(leftValue) && isRecord(rightValue)) {
    for (const child of children) {
      pushFact(diffs, unknowns, `${path}.${child}`, leftValue[child], rightValue[child]);
    }
    return;
  }
  pushFact(diffs, unknowns, path, leftValue, rightValue);
}

function compareCaveats(
  diffs: CompareFieldDiff[],
  unknowns: string[],
  left: unknown,
  right: unknown,
) {
  const leftValue = absent(left);
  const rightValue = absent(right);
  if (leftValue == null && rightValue == null) {
    unknowns.push("caveats");
    return;
  }
  if (Array.isArray(leftValue) && Array.isArray(rightValue)) {
    const leftSorted = sortedCaveats(leftValue.map((entry) => String(entry)));
    const rightSorted = sortedCaveats(rightValue.map((entry) => String(entry)));
    if (
      leftSorted.length === rightSorted.length &&
      leftSorted.every((entry, index) => entry === rightSorted[index])
    ) {
      return;
    }
    diffs.push({ path: "caveats", left: leftSorted, right: rightSorted });
    return;
  }
  diffs.push({ path: "caveats", left: asJson(leftValue), right: asJson(rightValue) });
}

function comparePair(
  left: ComparePreviewItem,
  right: ComparePreviewItem,
): { diffs: CompareFieldDiff[]; unknowns: string[]; sizeEqual: boolean } {
  const diffs: CompareFieldDiff[] = [];
  const unknowns: string[] = [];
  pushFact(diffs, unknowns, "disposition", left.disposition, right.disposition);
  pushFact(diffs, unknowns, "mismatch_reason", left.mismatch_reason, right.mismatch_reason);
  pushFact(diffs, unknowns, "source_size_bytes", left.source_size_bytes, right.source_size_bytes);
  pushFact(diffs, unknowns, "hardlink_count", left.hardlink_count, right.hardlink_count);
  pushFact(
    diffs,
    unknowns,
    "embedded_subtitles",
    left.embedded_subtitles,
    right.embedded_subtitles,
  );
  compareParent(diffs, unknowns, "probed", PROBE_CHILDREN, left.probed, right.probed);
  compareParent(
    diffs,
    unknowns,
    "track_changes",
    TRACK_CHILDREN,
    left.track_changes,
    right.track_changes,
  );
  compareCaveats(diffs, unknowns, left.caveats, right.caveats);
  pushFact(diffs, unknowns, "error_class", left.error_class, right.error_class);
  const leftSize = absent(left.source_size_bytes);
  const rightSize = absent(right.source_size_bytes);
  const sizeEqual = isInteger(leftSize) && isInteger(rightSize) && leftSize === rightSize;
  return { diffs, unknowns, sizeEqual };
}

function comparePolicy(left: PreflightPolicy, right: PreflightPolicy): CompareFieldDiff[] {
  const diffs: CompareFieldDiff[] = [];
  for (const key of POLICY_KEYS) {
    if (!Object.is(left[key], right[key])) {
      diffs.push({ path: key, left: asJson(left[key]), right: asJson(right[key]) });
    }
  }
  return diffs;
}

function displayFor(tallies: CompareTallies, policyEqual: boolean): CompareDisplay {
  const differ = tallies.stored_facts_differ;
  const equal = tallies.stored_facts_equal;
  const duplicate = tallies.duplicate_identity;
  const allZero =
    differ === 0 &&
    equal === 0 &&
    duplicate === 0 &&
    tallies.observed_only_on_left === 0 &&
    tallies.observed_only_on_right === 0;
  const policyDiffers = !policyEqual;
  return {
    zero_shared_identities: differ === 0 && equal === 0 && duplicate === 0 && !allZero,
    empty_stored_rows: allZero,
    facts_equal: differ === 0 && equal >= 1,
    facts_mixed: equal >= 1 && differ >= 1,
    policy_differs_facts_equal: policyDiffers && equal >= 1 && differ === 0,
    policy_and_facts_differ: policyDiffers && differ >= 1,
    policy_equal_facts_differ: policyEqual && differ >= 1,
    policy_differs_no_paired_row: policyDiffers && equal === 0 && differ === 0 && duplicate === 0,
    policy_differs_ambiguous_pairs: policyDiffers && equal === 0 && differ === 0 && duplicate >= 1,
    tallies_known: true,
  };
}

function canonicalPolicy(policy: ComparePreviewHeader["policy"]): CompareJson {
  if (policy == null) return null;
  const source = policy as { [key: string]: unknown };
  const out: { [key: string]: CompareJson } = {};
  for (const key of POLICY_KEYS) {
    if (Object.prototype.hasOwnProperty.call(source, key)) out[key] = asJson(source[key]);
  }
  for (const key of Object.keys(source).sort()) {
    if (!Object.prototype.hasOwnProperty.call(out, key)) out[key] = asJson(source[key]);
  }
  return out;
}

function canonicalCounts(counts: PreflightCounts): { [key: string]: CompareJson } {
  return {
    matches: asJson(counts.matches),
    skipped_hdr: asJson(counts.skipped_hdr),
    would_encode: asJson(counts.would_encode),
    probe_failed: asJson(counts.probe_failed),
    source_missing: asJson(counts.source_missing),
  };
}

export function headerConsistencyStamp(header: ComparePreviewHeader): string {
  const source = header as unknown as { [key: string]: unknown };
  const out: { [key: string]: CompareJson } = {};
  for (const field of HEADER_FIELDS) {
    if (field === "policy") {
      out.policy = canonicalPolicy(header.policy);
      continue;
    }
    if (field === "counts") {
      out.counts = canonicalCounts(header.counts);
      continue;
    }
    if (field === "caveats") {
      out.caveats = sortedCaveats(header.caveats ?? []);
      continue;
    }
    out[field] = asJson(source[field]);
  }
  return JSON.stringify(out);
}

export function defaultRightPreviewId(a: ComparePreviewHeader, b: ComparePreviewHeader): string {
  const useCreated = a.started_at == null || b.started_at == null;
  const aTime = useCreated ? a.created_at : a.started_at;
  const bTime = useCreated ? b.created_at : b.started_at;
  if (aTime !== bTime) {
    if (aTime != null && bTime != null && aTime > bTime) return a.preview_id;
    return b.preview_id;
  }
  return a.preview_id > b.preview_id ? a.preview_id : b.preview_id;
}

export function orientStoredSides(
  left: ComparePreviewSide,
  right: ComparePreviewSide,
  swapped: boolean,
): { left: ComparePreviewSide; right: ComparePreviewSide } {
  const rightId = defaultRightPreviewId(left.header, right.header);
  const naturalRight = left.header.preview_id === rightId ? left : right;
  const naturalLeft = naturalRight === left ? right : left;
  if (!swapped) return { left: naturalLeft, right: naturalRight };
  return { left: naturalRight, right: naturalLeft };
}

function dispositionLine(side: string, counts: PreflightCounts): string {
  const parts = COUNT_KEYS.map((key) => `${key} ${counts[key]}`);
  return `${side} report stored disposition totals: ${parts.join(", ")}.`;
}

export function comparisonSentences(
  result: StoredPreviewComparison,
  context: {
    leftCounts: PreflightCounts;
    rightCounts: PreflightCounts;
    staleLabels: readonly string[];
  } | null,
): string[] {
  const outcomeSentence = COMPARE_COPY[result.outcome];
  if (
    result.outcome !== "stored_rows_complete" ||
    result.tallies == null ||
    result.display.tallies_known !== true
  ) {
    return [outcomeSentence];
  }
  const sentences: string[] = [outcomeSentence];
  if (result.truncation?.left.truncated || result.truncation?.right.truncated) {
    sentences.push(COMPARE_COPY.truncation);
  } else {
    sentences.push(COMPARE_COPY.not_truncated_still_not_same_library);
  }
  if (context && context.staleLabels.length > 0) {
    sentences.push(...context.staleLabels);
    sentences.push(COMPARE_COPY.stale_not_a_count);
  }
  if (context) {
    sentences.push(dispositionLine("Left", context.leftCounts));
    sentences.push(dispositionLine("Right", context.rightCounts));
    sentences.push(COMPARE_COPY.counts_are_not_a_diff);
  }
  if (result.display.empty_stored_rows) sentences.push(COMPARE_COPY.empty_stored_rows);
  if (result.display.zero_shared_identities) sentences.push(COMPARE_COPY.zero_shared_identities);
  if (result.kind_filter_differs) sentences.push(COMPARE_COPY.kind_filter);
  if (result.run_bounds_differ) sentences.push(COMPARE_COPY.run_bounds);
  if (result.display.policy_equal_facts_differ)
    sentences.push(COMPARE_COPY.policy_equal_facts_differ);
  if (result.display.policy_and_facts_differ) sentences.push(COMPARE_COPY.policy_and_facts_differ);
  if (result.display.policy_differs_facts_equal) {
    sentences.push(COMPARE_COPY.policy_differs_facts_equal);
  }
  if (result.display.policy_differs_no_paired_row) {
    sentences.push(COMPARE_COPY.policy_differs_no_paired_row);
  }
  if (result.display.policy_differs_ambiguous_pairs) {
    sentences.push(COMPARE_COPY.policy_differs_ambiguous_pairs);
  }
  if (result.display.facts_equal) {
    sentences.push(COMPARE_COPY.facts_equal);
    sentences.push(COMPARE_COPY.size_is_not_content);
  }
  if (result.display.facts_mixed) sentences.push(COMPARE_COPY.facts_mixed);
  return sentences;
}

export function compareStoredPreviewReports(input: {
  itemsComplete: boolean;
  left: ComparePreviewSide;
  right: ComparePreviewSide;
}): StoredPreviewComparison {
  const blocked = storedPreviewHeaderGate(input.left.header, input.right.header);
  if (blocked) return blocked;
  if (!input.itemsComplete) return blockedStoredComparison("incomplete", "pages_remaining");
  if (overBudget(input.left) || overBudget(input.right)) {
    return blockedStoredComparison("unavailable", "over_budget");
  }
  if (
    input.left.reportedTotal !== input.left.items.length ||
    input.right.reportedTotal !== input.right.items.length
  ) {
    return blockedStoredComparison("unavailable", "page_mismatch");
  }
  if (
    input.left.header.processed_count !== input.left.items.length ||
    input.right.header.processed_count !== input.right.items.length ||
    !countsMatch(input.left.header, input.left.items) ||
    !countsMatch(input.right.header, input.right.items)
  ) {
    return blockedStoredComparison("unavailable", "counts_mismatch");
  }
  for (const item of [...input.left.items, ...input.right.items]) {
    if (!identityOk(item)) return blockedStoredComparison("unavailable", "unknown_identity");
  }

  const groups = new Map<string, { left: ComparePreviewItem[]; right: ComparePreviewItem[] }>();
  const add = (side: "left" | "right", item: ComparePreviewItem) => {
    const fileId = item.file_id.toLowerCase();
    const key = `${item.kind}:${fileId}`;
    const group = groups.get(key) ?? { left: [], right: [] };
    group[side].push(item);
    groups.set(key, group);
  };
  for (const item of input.left.items) add("left", item);
  for (const item of input.right.items) add("right", item);

  const rows: CompareRow[] = [];
  for (const [key, group] of groups) {
    const separator = key.indexOf(":");
    const kind = key.slice(0, separator) as "movie" | "episode";
    const fileId = key.slice(separator + 1);
    const identity = { kind, file_id: fileId };
    if (group.left.length >= 2 || group.right.length >= 2) {
      rows.push({
        identity,
        class: "duplicate_identity",
        field_diffs: [],
        matched_unknown_paths: [],
        stored_size_equal: false,
      });
      continue;
    }
    if (group.left.length === 1 && group.right.length === 0) {
      rows.push({
        identity,
        class: "observed_only_on_left",
        field_diffs: [],
        matched_unknown_paths: [],
        stored_size_equal: false,
      });
      continue;
    }
    if (group.left.length === 0 && group.right.length === 1) {
      rows.push({
        identity,
        class: "observed_only_on_right",
        field_diffs: [],
        matched_unknown_paths: [],
        stored_size_equal: false,
      });
      continue;
    }
    const paired = comparePair(group.left[0], group.right[0]);
    if (paired.diffs.length > 0) {
      rows.push({
        identity,
        class: "stored_facts_differ",
        field_diffs: paired.diffs,
        matched_unknown_paths: [],
        stored_size_equal: false,
      });
      continue;
    }
    rows.push({
      identity,
      class: "stored_facts_equal",
      field_diffs: [],
      matched_unknown_paths: [...paired.unknowns].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)),
      stored_size_equal: paired.sizeEqual,
    });
  }

  rows.sort((a, b) => {
    const byClass = ROW_CLASS_ORDER[a.class] - ROW_CLASS_ORDER[b.class];
    if (byClass !== 0) return byClass;
    const byKind = KIND_ORDER[a.identity.kind] - KIND_ORDER[b.identity.kind];
    if (byKind !== 0) return byKind;
    if (a.identity.file_id < b.identity.file_id) return -1;
    if (a.identity.file_id > b.identity.file_id) return 1;
    return 0;
  });

  const tallies: CompareTallies = {
    stored_facts_differ: 0,
    observed_only_on_left: 0,
    observed_only_on_right: 0,
    stored_facts_equal: 0,
    duplicate_identity: 0,
  };
  for (const row of rows) tallies[row.class] += 1;

  const leftPolicy = input.left.header.policy as PreflightPolicy;
  const rightPolicy = input.right.header.policy as PreflightPolicy;
  const policyDiffs = comparePolicy(leftPolicy, rightPolicy);
  const policyEqual = policyDiffs.length === 0;

  return {
    ...fixedClaims(),
    outcome: "stored_rows_complete",
    reason: null,
    tallies,
    rows,
    rows_included: true,
    policy_fields_equal: policyEqual,
    policy_field_diffs: policyDiffs,
    truncation: {
      left: {
        truncated: input.left.header.truncated,
        reason: input.left.header.truncation_reason,
      },
      right: {
        truncated: input.right.header.truncated,
        reason: input.right.header.truncation_reason,
      },
      included_in_tallies: false,
    },
    kind_filter_differs: input.left.header.kind !== input.right.header.kind,
    run_bounds_differ:
      input.left.header.limit_files !== input.right.header.limit_files ||
      input.left.header.time_budget_seconds !== input.right.header.time_budget_seconds,
    stale_caveat_in_tallies: false,
    file_ids_in_result: rows.map((row) => row.identity.file_id),
    display: displayFor(tallies, policyEqual),
  };
}
