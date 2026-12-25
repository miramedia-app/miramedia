"use client";

import { toast } from "sonner";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";
import { getUpdates, triggerCheck } from "@/lib/api/gen/endpoints/system/system";

/** Only a check that found a release can say that this version is the latest. */
export function updateStatusText(info: AnyObj): string {
  if (!info.enabled) return "Update checks are off.";
  if (!info.latest_version) {
    const found = info.last_success_at as string | null;
    const last = found
      ? `The last successful check was at ${new Date(found).toLocaleString()}.`
      : "No check was successful since the last start.";
    return `It is not known if an update is available. ${last} See the log for the cause.`;
  }
  return "You are on the latest version.";
}

export function UpdatesTab({
  updates,
  setUpdatesPath,
}: {
  updates: AnyObj;
  setUpdatesPath: SetPath;
}) {
  const qc = useQueryClient();
  const upd = updates;

  const updateInfoQuery = useQuery({
    queryKey: ["system", "updates"],
    queryFn: async ({ signal }) => (await getUpdates(undefined, { signal })) ?? null,
    retry: false,
  });

  const info = updateInfoQuery.data as AnyObj | null | undefined;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Update Status</CardTitle>
          <CardDescription>Current build, latest release, and manual check.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {updateInfoQuery.isLoading ? (
            <p className="text-sm text-muted-foreground">Loading…</p>
          ) : updateInfoQuery.isError ? (
            <div className="flex items-center gap-2">
              <p className="text-sm text-muted-foreground">Could not fetch update info.</p>
              <Button variant="outline" size="sm" onClick={() => updateInfoQuery.refetch()}>
                Try again
              </Button>
            </div>
          ) : !info ? (
            <p className="text-sm text-muted-foreground">Could not fetch update info.</p>
          ) : (
            <>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="space-y-0.5">
                  <p className="text-xs text-muted-foreground">Current version</p>
                  <p className="font-mono text-sm">
                    {(info.current_version as string) ?? "unknown"}
                  </p>
                </div>
                <div className="space-y-0.5">
                  <p className="text-xs text-muted-foreground">Latest version</p>
                  <p className="font-mono text-sm">
                    {(info.latest_version as string) ?? "unknown"}
                  </p>
                </div>
                <div className="space-y-0.5">
                  <p className="text-xs text-muted-foreground">Last checked</p>
                  <p className="text-sm">
                    {(() => {
                      const t = info.last_checked_at as string | null;
                      return t ? new Date(t).toLocaleString() : "never";
                    })()}
                  </p>
                </div>
                <div className="space-y-0.5">
                  <p className="text-xs text-muted-foreground">Repo</p>
                  <p className="font-mono text-sm">{info.repo as string}</p>
                </div>
              </div>
              {info.update_available ? (
                <div className="space-y-2 rounded-md border border-amber-500/40 bg-amber-500/5 px-3 py-2 text-sm">
                  <p>
                    Update available.{" "}
                    {info.release_url ? (
                      <a
                        className="underline"
                        href={info.release_url as string}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Release notes
                      </a>
                    ) : null}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Apply updates on the host with{" "}
                    <code className="rounded bg-muted px-1 py-0.5 text-[0.7rem]">
                      docker compose pull &amp;&amp; docker compose up -d
                    </code>
                    .
                  </p>
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">{updateStatusText(info)}</p>
              )}
              <div className="flex flex-wrap gap-2">
                <Button
                  variant="outline"
                  onClick={async () => {
                    try {
                      const checked = await triggerCheck();
                      await qc.invalidateQueries({ queryKey: ["system", "updates"] });
                      if (checked.latest_version) toast.success("Update check complete");
                      else toast.error(updateStatusText({ ...checked }));
                    } catch {
                      toast.error("Update check failed");
                    }
                  }}
                >
                  Check now
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Update Settings</CardTitle>
          <CardDescription>
            How often we poll the upstream repo for new releases. Updates are applied on the host
            with Docker Compose.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5 pr-4">
              <Label className="text-sm font-medium">
                Check for updates
                <OverrideMarker path={["updates", "enabled"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                When off, no background checks run and the status panel is static.
              </p>
            </div>
            <Switch
              checked={Boolean(upd.enabled ?? true)}
              onCheckedChange={(v) => setUpdatesPath(["enabled"], v)}
            />
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                GitHub repo
                <OverrideMarker path={["updates", "repo"]} />
              </Label>
              <Input
                value={String(upd.repo ?? "")}
                onChange={(e) => setUpdatesPath(["repo"], e.target.value)}
                placeholder="owner/name"
              />
            </div>
            <div className="space-y-2">
              <Label>
                Check interval (hours)
                <OverrideMarker path={["updates", "check_interval_hours"]} />
              </Label>
              <Input
                type="number"
                min={1}
                value={Number(upd.check_interval_hours ?? "") || ""}
                onChange={(e) =>
                  setUpdatesPath(["check_interval_hours"], Number(e.target.value) || 0)
                }
              />
            </div>
            <div className="space-y-2">
              <Label>
                Cache TTL (seconds)
                <OverrideMarker path={["updates", "cache_ttl_seconds"]} />
              </Label>
              <Input
                type="number"
                min={0}
                value={Number(upd.cache_ttl_seconds ?? "") || ""}
                onChange={(e) => setUpdatesPath(["cache_ttl_seconds"], Number(e.target.value) || 0)}
              />
              <p className="text-xs text-muted-foreground">
                How long the upstream release lookup is cached before refetch.
              </p>
            </div>
          </div>

          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5 pr-4">
              <Label className="text-sm font-medium">
                Include pre-releases
                <OverrideMarker path={["updates", "include_prereleases"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Surface beta/RC tags instead of only stable releases.
              </p>
            </div>
            <Switch
              checked={Boolean(upd.include_prereleases)}
              onCheckedChange={(v) => setUpdatesPath(["include_prereleases"], v)}
            />
          </div>

          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5 pr-4">
              <Label className="text-sm font-medium">
                Notify on new version
                <OverrideMarker path={["updates", "notify_on_new_version"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Send a notification through your configured channels when a newer version is
                detected.
              </p>
            </div>
            <Switch
              checked={Boolean(upd.notify_on_new_version)}
              onCheckedChange={(v) => setUpdatesPath(["notify_on_new_version"], v)}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
