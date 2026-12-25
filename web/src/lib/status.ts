/**
 * Storage unknown must stay unknown — never coerce failed loads or unhashed
 * files to healthy/zero.
 */
import type { StorageHealthFile, StorageRepairRequest } from "@/lib/api/gen/models";

export type StorageRepair = {
  action: StorageRepairRequest["action"];
  label: string;
  title: string;
  description: string;
  done: string;
};

const REMOVE_RECORD: StorageRepair = {
  action: "remove_record",
  label: "Remove the Record",
  title: "Remove the record of this file?",
  description:
    "MiraMedia examines the disk again first. If the file is there, the record stays. Then MiraMedia can search for the title again.",
  done: "Record removed",
};

/** The repairs that the server accepts for each state (`miramedia/storage/repairs.py`). */
export const STORAGE_REPAIRS: Partial<Record<StorageHealthFile["state"], StorageRepair[]>> = {
  missing: [REMOVE_RECORD],
  orphaned: [REMOVE_RECORD],
  corrupt: [
    {
      action: "accept_checksum",
      label: "Accept the Current File",
      title: "Accept the current file?",
      description:
        "The next audit reads the checksum again from the disk. The file stays as it is.",
      done: "File accepted",
    },
    {
      action: "dismiss_mismatch",
      label: "Dismiss the Error",
      title: "Dismiss the checksum error?",
      description: "The old checksum stays. The next audit compares the file with it again.",
      done: "Error dismissed",
    },
  ],
};

export const STATUS_ERROR_MESSAGE =
  "Unable to load status. Check that the server is reachable and try again.";

export const STORAGE_HEALTH_ERROR_MESSAGE =
  "Unable to load storage status. Check that the server is reachable and try again.";

export const STORAGE_SEARCH_INVALID_MESSAGE =
  "Search text must be 200 characters or fewer and cannot contain a NUL character.";

// Server limits on GET /diagnostics/storage/files: `limit` and `q` (in code points).
export const STORAGE_PAGE_SIZE_MAX = 100;
const STORAGE_SEARCH_MAX_LENGTH = 200;

export const STORAGE_HEALTH_COPY = {
  missingNote:
    "A daily check looks for missing files. It ignores a library folder that is absent, empty, or not readable.",
  integrityOff:
    "Integrity audit is off. Imported files are not hashed; this is not a failure count.",
  integrityOnUnknown: "Not yet hashed. The next audit pass will baseline or verify these files.",
  allClear: "No file problems found.",
  inaccessible: "This library root is inaccessible. Files were not marked missing.",
  hashingDisabled: "Hashing disabled — imported files have no SHA1.",
} as const;

export const STATUS_TABS = [
  "storage",
  "database",
  "scheduler",
  "notifications",
  "blocked",
  "ignored",
  "encode",
  "feeds",
  "recovery",
] as const;
export type StatusTab = (typeof STATUS_TABS)[number];

export type StorageHealthSqlState = Exclude<StorageHealthFile["state"], "inaccessible">;

export type StorageHealthListParams = {
  tab: StatusTab;
  page: number;
  pageSize: number;
  offset: number;
  limit: number;
  state?: StorageHealthSqlState;
  mediaType?: "show" | "movie";
  q?: string;
  detailMediaType?: "show" | "movie";
  detailFileId?: string;
};

const SQL_STATES: ReadonlySet<string> = new Set([
  "corrupt",
  "unknown",
  "orphaned",
  "pending",
  "healthy",
]);

const TABS: ReadonlySet<string> = new Set(STATUS_TABS);

// A malformed inner percent escape must not throw during render.
function decodeStorageFilterToken(token: string): string | undefined {
  try {
    return decodeURIComponent(token);
  } catch {
    return undefined;
  }
}

export function parseStatusTab(params: { get(name: string): string | null }): StatusTab {
  const tab = params.get("tab") ?? "storage";
  return TABS.has(tab) ? (tab as StatusTab) : "storage";
}

export function parseStorageHealthSearch(params: {
  get(name: string): string | null;
}): StorageHealthListParams {
  const pageRaw = params.get("p");
  const psRaw = params.get("ps");
  const page = Math.max(1, Number.parseInt(pageRaw ?? "1", 10) || 1);
  const pageSize = Math.min(
    STORAGE_PAGE_SIZE_MAX,
    Math.max(1, Number.parseInt(psRaw ?? "50", 10) || 50),
  );
  const q = (params.get("q") ?? "").trim() || undefined;
  const filters = params.get("f") ?? "";
  let state: StorageHealthSqlState | undefined;
  let mediaType: "show" | "movie" | undefined;
  for (const segment of filters.split("&")) {
    if (!segment || segment.startsWith("!")) continue;
    const [facetId, rawValues = ""] = segment.split(":");
    const value = decodeStorageFilterToken(rawValues.split(",")[0]?.trim() ?? "");
    if (value == null) continue;
    if (facetId === "state" && SQL_STATES.has(value)) {
      state = value as StorageHealthSqlState;
    }
    if (facetId === "media_type" && (value === "show" || value === "movie")) {
      mediaType = value;
    }
  }
  const mt = params.get("mt");
  const fid = params.get("fid");
  return {
    tab: parseStatusTab(params),
    page,
    pageSize,
    offset: (page - 1) * pageSize,
    limit: pageSize,
    state,
    mediaType,
    q,
    detailMediaType: mt === "show" || mt === "movie" ? mt : undefined,
    detailFileId: fid && fid.length > 0 ? fid : undefined,
  };
}

/** Why the server would reject this trimmed search text, or null when it is sendable. */
export function storageSearchQueryProblem(q: string | undefined): "too_long" | "nul" | null {
  if (!q) return null;
  if (q.includes("\u0000")) return "nul";
  if ([...q].length > STORAGE_SEARCH_MAX_LENGTH) return "too_long";
  return null;
}

/** True when the URL's raw `ps` parses above the page size the server accepts. */
export function storagePageSizeOverflow(params: { get(name: string): string | null }): boolean {
  return Number.parseInt(params.get("ps") ?? "", 10) > STORAGE_PAGE_SIZE_MAX;
}

export function storageHealthFilterParam(args: {
  state?: StorageHealthSqlState;
  mediaType?: "show" | "movie";
}): string {
  const parts: string[] = [];
  if (args.state) parts.push(`state:${args.state}`);
  if (args.mediaType) parts.push(`media_type:${args.mediaType}`);
  return parts.join("&");
}

export type StorageHealthCountsView = {
  imported: number;
  healthy: number;
  unknown: number;
  corrupt: number;
  orphaned: number;
  pending: number;
  missing: number;
};

export type StorageHealthView =
  | { status: "pending" }
  | { status: "error"; message: string }
  | { status: "success"; counts: StorageHealthCountsView };

export function storageHealthViewState(args: {
  isPending: boolean;
  isError: boolean;
  data: StorageHealthCountsView | null | undefined;
}): StorageHealthView {
  if (args.data != null) {
    return { status: "success", counts: args.data };
  }
  if (args.isError) {
    return { status: "error", message: STORAGE_HEALTH_ERROR_MESSAGE };
  }
  return { status: "pending" };
}

export function storageHealthUnknownHint(args: {
  integrityEnabled: boolean;
  unknown: number;
}): string | null {
  if (args.unknown <= 0) return null;
  return args.integrityEnabled
    ? STORAGE_HEALTH_COPY.integrityOnUnknown
    : STORAGE_HEALTH_COPY.integrityOff;
}

export function storageHealthTitleHref(mediaType: "show" | "movie", mediaId: string): string {
  return mediaType === "show" ? `/dashboard/shows/${mediaId}` : `/dashboard/movies/${mediaId}`;
}

export function storageHealthImportsHref(): string {
  return "/dashboard/imports";
}

export function storageHealthAllClear(counts: StorageHealthCountsView): boolean {
  return (
    counts.missing === 0 &&
    counts.corrupt === 0 &&
    counts.orphaned === 0 &&
    counts.pending === 0 &&
    counts.unknown === 0
  );
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let n = bytes;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i += 1;
  }
  const value = i === 0 || n >= 10 ? String(Math.round(n)) : n.toFixed(1);
  return `${value} ${units[i]}`;
}

export function volumeUsedPercent(args: {
  used_bytes?: number | null;
  total_bytes?: number | null;
}): number | null {
  if (
    args.used_bytes == null ||
    args.total_bytes == null ||
    args.total_bytes <= 0 ||
    args.used_bytes < 0
  ) {
    return null;
  }
  return Math.min(100, Math.max(0, (args.used_bytes / args.total_bytes) * 100));
}

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export function humanizeCron(cron: string | null | undefined): string {
  if (!cron) return "—";
  const parts = cron.trim().split(/\s+/);
  if (parts.length !== 5) return cron;
  const [minute, hour, dayOfMonth, month, dayOfWeek] = parts;
  if (dayOfMonth === "*" && month === "*") {
    if (hour === "*" && (minute === "*" || minute === "*/1")) return "Every minute";
    if (hour === "*" && minute.startsWith("*/")) {
      const n = Number(minute.slice(2));
      if (Number.isFinite(n) && n > 0) return n === 1 ? "Every minute" : `Every ${n} minutes`;
    }
    if (minute === "0" && hour === "*") return "Hourly";
    if (minute === "0" && hour.startsWith("*/")) {
      const n = Number(hour.slice(2));
      if (Number.isFinite(n) && n > 0) return n === 1 ? "Hourly" : `Every ${n} hours`;
    }
    if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && dayOfWeek === "*") {
      return `Daily at ${hour.padStart(2, "0")}:${minute.padStart(2, "0")}`;
    }
    if (/^\d+$/.test(minute) && /^\d+$/.test(hour) && /^\d+$/.test(dayOfWeek)) {
      const day = WEEKDAYS[Number(dayOfWeek)];
      if (day) {
        return `Weekly on ${day} at ${hour.padStart(2, "0")}:${minute.padStart(2, "0")}`;
      }
    }
  }
  return cron;
}

/** Server-derived scheduler worker text. Age and the browser clock are not inputs. */
export const SCHEDULER_POLL_INTERVAL_MS = 15_000;

export const SCHEDULER_HEALTH_NOTE =
  "Queue counts are waiting messages, and a heartbeat is an observation, not proof that every job succeeded.";

export const WORKER_HEALTH_UNKNOWN_REPORT =
  "Worker health is unknown because the database read failed. This is not a healthy scheduler and it is not zero workers.";

export const WORKER_HEALTH_NOT_PUBLISHED = "No scheduler has published worker health.";

const WORKER_ROLE_UNKNOWN = "Unknown. No health has been published for this worker.";

const STOPPED_STATE_TEXT: Record<string, string> = {
  graceful: "Stopped during shutdown.",
  fail_stop: "Stopped because another worker failed. This worker is not the failed worker.",
  leadership_lost:
    "Stopped because this process lost the scheduler lock. This is not a worker failure.",
  not_started: "This worker did not start.",
};

export function schedulerPollInterval(enabled: boolean): number | false {
  return enabled ? SCHEDULER_POLL_INTERVAL_MS : false;
}

export function workerRoleLabel(role: string): string {
  const text = role.trim().replaceAll("_", " ");
  if (!text) return "—";
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function workerHealthStateText(worker: {
  state?: string | null;
  stop_reason?: string | null;
  error_class?: string | null;
}): string {
  switch (worker.state) {
    case "healthy":
      return "Running. Last observation is within 45 seconds.";
    case "starting":
      return "Started by the scheduler leader. It has not reported running.";
    case "stale":
      return "No observation within 45 seconds. This is not a recorded stop or failure.";
    case "failed": {
      const errorClass = worker.error_class?.trim() ? worker.error_class : "—";
      return `Stopped unexpectedly. Error class: ${errorClass}. This is the exception class, not the error text.`;
    }
    case "stopped":
      if (worker.stop_reason && STOPPED_STATE_TEXT[worker.stop_reason]) {
        return STOPPED_STATE_TEXT[worker.stop_reason];
      }
      return "Stopped. The stop reason was not recorded.";
    default:
      return WORKER_ROLE_UNKNOWN;
  }
}

/**
 * Notification delivery health. Every state comes from the server's database clock and
 * settings revision; the browser clock and stored_outcome never choose the badge.
 */
export const NOTIFICATIONS_POLL_INTERVAL_MS = 5_000;

export const NOTIFICATION_DELIVERY_NOTES = [
  "A saved in-app notification is not an external delivery.",
  "Adapter accepted means the provider took the message. It is not a read receipt.",
  "A suppressed duplicate was not sent, so it is not a delivery.",
  "Stale suppression is an old observation, not current suppression.",
] as const;

export const NOTIFICATION_DELIVERY_UNKNOWN =
  "Delivery health is unknown because the read failed or settings changed during the read. This is not a healthy or failed result.";

export const NOTIFICATION_READER_NOT_ALIGNED =
  "This server has not applied the latest settings revision yet, so no provider result is judged current.";

type NotificationDelivery = "success" | "failure" | "stale" | "unknown";

const NOTIFICATION_PROVIDER_LABELS: Record<string, string> = {
  email: "Email",
  gotify: "Gotify",
  ntfy: "ntfy",
  pushover: "Pushover",
  webhook: "Webhook",
};

const NOTIFICATION_DELIVERY_LABELS: Record<NotificationDelivery, string> = {
  success: "Adapter accepted",
  failure: "Adapter failed",
  stale: "Stale",
  unknown: "Unknown",
};

const NOTIFICATION_CONFIGURATION_TEXT: Record<string, string> = {
  configured: "Enabled and built on this server.",
  disabled: "Disabled in settings.",
  enabled_unbuilt: "Enabled, but this server could not build the provider.",
};

const SUPPRESSION_LABELS: Record<string, string> = {
  suppressed: "Suppressed",
  stale: "Stale",
  unknown: "Unknown",
};

export function notificationsPollInterval(enabled: boolean): number | false {
  return enabled ? NOTIFICATIONS_POLL_INTERVAL_MS : false;
}

export function notificationProviderLabel(providerId: string): string {
  return NOTIFICATION_PROVIDER_LABELS[providerId] ?? providerId;
}

export function notificationDeliveryLabel(delivery: NotificationDelivery): string {
  return NOTIFICATION_DELIVERY_LABELS[delivery];
}

export function notificationConfigurationText(configuration: string): string {
  return NOTIFICATION_CONFIGURATION_TEXT[configuration] ?? "Configuration unknown.";
}

export function notificationStoredOutcomeText(outcome: string | null | undefined): string {
  if (outcome === "success") return NOTIFICATION_DELIVERY_LABELS.success;
  if (outcome === "failure") return NOTIFICATION_DELIVERY_LABELS.failure;
  return "—";
}

function staleWindowText(staleAfterSeconds: number): string {
  return `${Math.round(staleAfterSeconds / 60)} minutes`;
}

export function notificationDeliveryText(
  provider: { delivery: NotificationDelivery; revision_matches?: boolean | null },
  staleAfterSeconds: number,
): string {
  const window = staleWindowText(staleAfterSeconds);
  switch (provider.delivery) {
    case "success":
      return `The adapter accepted a message within ${window} at the current settings revision.`;
    case "failure":
      return "The last adapter attempt at the current settings revision failed.";
    case "stale":
      return provider.revision_matches === false
        ? "Recorded under an older settings revision. Not judged current."
        : `Accepted more than ${window} ago. Not judged current.`;
    default:
      return "No current adapter result.";
  }
}

export function suppressionLabel(state: string): string {
  return SUPPRESSION_LABELS[state] ?? SUPPRESSION_LABELS.unknown;
}

export function suppressionText(state: string, staleAfterSeconds: number): string {
  switch (state) {
    case "suppressed":
      return `A duplicate was suppressed within ${staleWindowText(staleAfterSeconds)} at the current settings revision.`;
    case "stale":
      return "The last suppression is old or from an older settings revision. It is not current suppression.";
    default:
      return "No current suppression observation.";
  }
}

/** Format a server-computed age. Never derived from the browser clock. */
export function formatAgeSeconds(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds) || seconds < 0) return "—";
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}
