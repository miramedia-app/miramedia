import type { EncodeJobRead, EncodeStatus } from "../src/lib/api/gen/models";
import type { ApiHandler } from "./fixtures";
type Job = EncodeJobRead;
export function createEncodeMockState() {
  const jobs: Job[] = Array.from({ length: 57 }, (_, i) => ({
    id: `00000000-0000-0000-0001-${String(i + 1).padStart(12, "0")}`,
    file_id: `00000000-0000-0000-0002-${String(i + 1).padStart(12, "0")}`,
    kind: i % 2 ? "episode" : "movie",
    title:
      i % 2 ? `Sample Show S01E${String(i + 1).padStart(2, "0")}` : `Sample Movie ${i + 1} (2020)`,
    status:
      i === 0
        ? "running"
        : i === 1
          ? "pending"
          : i === 2
            ? "failed"
            : i === 3
              ? "cancelled"
              : "completed",
    executor: "native",
    progress_pct: i === 0 ? 42 : i > 3 ? 100 : 0,
    fps: null,
    speed: i === 0 ? "1.4x" : null,
    eta_seconds: null,
    source_size_bytes: 1024 ** 3,
    output_size_bytes: null,
    created_at: new Date(Date.UTC(2026, 8, 30, 0, 0, 57 - i)).toISOString(),
    error: i === 2 ? "Not enough disk space for the working file." : null,
    started_at: null,
    finished_at: null,
  }));
  return { jobs, paused: false, enabled: true, failAction: false };
}
export function encodeApiRoutes(
  state: ReturnType<typeof createEncodeMockState>,
): Record<string, ApiHandler> {
  const snapshot = (): EncodeStatus => ({
    enabled: state.enabled,
    paused: state.paused,
    in_window: true,
    ffmpeg_available: true,
    backend: "native",
    running: state.jobs.filter((j) => j.status === "running").length,
    pending: state.jobs.filter((j) => j.status === "pending").length,
    max_concurrent: 1,
    running_jobs: state.jobs
      .filter((j) => j.status === "running")
      .map((j) => ({
        id: j.id,
        kind: j.kind,
        file_id: j.file_id,
        progress_pct: j.progress_pct,
        speed: j.speed,
      })),
    failed_last: state.jobs
      .filter((j) => j.status === "failed")
      .map((j) => ({ id: j.id, error: j.error, finished_at: j.finished_at })),
    bytes_reclaimed: 1024 ** 3,
  });
  const mutate = (fn: () => void) => {
    if (state.failAction)
      return { status: 409, body: { detail: "Job changed on the server. Reload and try again." } };
    fn();
    return { status: 204 };
  };
  const routes: Record<string, ApiHandler> = {
    "GET /api/v1/encode/status": () => ({ body: snapshot() }),
    "GET /api/v1/diagnostics/encode": () => ({ body: snapshot() }),
    "GET /api/v1/encode/jobs": (req) => {
      const q = new URL(req.url()).searchParams;
      const offset = Number(q.get("offset") ?? 0);
      const limit = Number(q.get("limit") ?? 50);
      const group = q.get("group");
      const active = (j: Job) => j.status === "pending" || j.status === "running";
      const items = state.jobs.filter(
        (j) =>
          (!q.get("status") || j.status === q.get("status")) &&
          (!group || (group === "active") === active(j)),
      );
      return {
        body: { items: items.slice(offset, offset + limit), total: items.length, offset, limit },
      };
    },
    "POST /api/v1/encode/scan": () =>
      state.failAction
        ? { status: 409, body: { detail: "Scan unavailable. Try again." } }
        : { status: 202, body: { status: "accepted" } },
    "POST /api/v1/encode/queue/pause": () =>
      mutate(() => {
        state.paused = true;
      }),
    "POST /api/v1/encode/queue/resume": () =>
      mutate(() => {
        state.paused = false;
      }),
  };
  for (const j of state.jobs) {
    routes[`POST /api/v1/encode/jobs/${j.id}/cancel`] = () =>
      mutate(() => {
        j.status = "cancelled";
      });
    routes[`POST /api/v1/encode/jobs/${j.id}/retry`] = () =>
      mutate(() => {
        j.status = "pending";
        j.error = null;
      });
  }
  return routes;
}
