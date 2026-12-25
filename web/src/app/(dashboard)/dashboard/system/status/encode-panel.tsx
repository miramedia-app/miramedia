"use client";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { getDiagnosticsEncode } from "@/lib/api/gen/endpoints/diagnostics/diagnostics";
import { qk } from "@/lib/query-keys";
import { formatBytes } from "@/lib/status";
export function StatusEncodePanel({ enabled }: { enabled: boolean }) {
  const query = useQuery({
    queryKey: qk.diagnostics.encode(),
    enabled,
    queryFn: ({ signal }) => getDiagnosticsEncode({ signal }),
    refetchInterval: (q) => (enabled ? (q.state.data?.running ? 5000 : 60000) : false),
  });
  if (query.isError)
    return (
      <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
        Failed to load encode status.
        <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
          Retry
        </Button>
      </div>
    );
  if (!query.data)
    return (
      <p role="status" aria-busy="true" className="text-sm text-muted-foreground">
        Loading encode status…
      </p>
    );
  const s = query.data;
  return (
    <Card>
      <CardHeader>
        <CardTitle>Encodes</CardTitle>
      </CardHeader>
      <CardContent className="space-y-6">
        <dl className="grid gap-4 lg:grid-cols-3">
          {[
            ["Enabled", s.enabled ? "Yes" : "No"],
            ["Backend", s.backend ?? "None"],
            ["Paused", s.paused ? "Yes" : "No"],
            ["In schedule window", s.in_window ? "Yes" : "No"],
            ["Encoder available", s.ffmpeg_available ? "Yes" : "No"],
            ["Running / maximum", `${s.running} / ${s.max_concurrent}`],
            ["Pending", String(s.pending)],
            ["Bytes reclaimed", formatBytes(s.bytes_reclaimed)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-sm text-muted-foreground">{label}</dt>
              <dd className="text-sm font-medium">{value}</dd>
            </div>
          ))}
        </dl>
        <section className="space-y-3">
          <h3 className="text-sm font-semibold">Running jobs</h3>
          {s.running_jobs.length ? (
            s.running_jobs.map((j) => (
              <div key={j.id} className="space-y-1">
                <p className="text-sm break-all">
                  {j.kind} · {j.file_id}
                </p>
                <Progress aria-label={`Encode progress for ${j.file_id}`} value={j.progress_pct} />
                <p className="text-xs tabular-nums">
                  {j.progress_pct.toFixed(1)}% {j.speed ? `· ${j.speed}` : ""}
                </p>
              </div>
            ))
          ) : (
            <p className="text-sm text-muted-foreground">No running encodes.</p>
          )}
        </section>
        <section className="space-y-3">
          <h3 className="text-sm font-semibold">Recent failures</h3>
          {s.failed_last.length ? (
            s.failed_last.map((f) => (
              <div key={f.id} className="text-sm">
                <p className="break-all">
                  {f.id}
                  {f.finished_at ? ` · ${new Date(f.finished_at).toLocaleString()}` : ""}
                </p>
                <p className="break-words text-destructive">{f.error ?? "No error detail"}</p>
              </div>
            ))
          ) : (
            <p className="text-sm text-muted-foreground">No recent failures.</p>
          )}
        </section>
      </CardContent>
    </Card>
  );
}
