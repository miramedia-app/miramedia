"use client";

import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SecretInput } from "@/components/ui/secret-input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { TestButton } from "@/components/ui/test-button";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { getAllUsers } from "@/lib/api/gen/endpoints/users/users";
import { listJellyfinUsers } from "@/lib/api/gen/endpoints/viewing-sync/viewing-sync";
import type { ViewingSyncSettingsSchema } from "@/lib/api/gen/models";
import { qk } from "@/lib/query-keys";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";
import { PolicyField, PolicySection, PolicySwitchRow } from "./policy-fields";
import { ViewingSyncResults } from "./viewing-sync-results";

const NOT_MAPPED = "none";

export type MappedUser = { id: string; name: string | null };

/** The users of the server, then the mapped users that the server does not have. */
export function mappableUsers(
  map: Record<string, string>,
  jellyfin: readonly { id: string; name: string }[],
): MappedUser[] {
  const key = (id: string) => id.replaceAll("-", "").toLowerCase();
  // Keep the key of the stored map, so a change does not add a second entry.
  const stored = new Map(Object.keys(map).map((id) => [key(id), id]));
  const known = jellyfin.map((user) => ({
    id: stored.get(key(user.id)) ?? user.id,
    name: user.name,
  }));
  const seen = new Set(jellyfin.map((user) => key(user.id)));
  const others = Object.keys(map)
    .filter((id) => map[id] && !seen.has(key(id)))
    .map((id) => ({ id, name: null }));
  return [...known, ...others];
}

export function ViewingSyncTab({
  viewingSync,
  setViewingSyncPath,
  dirty,
}: {
  viewingSync: AnyObj;
  setViewingSyncPath: SetPath;
  dirty: boolean;
}) {
  const sync = viewingSync as ViewingSyncSettingsSchema;
  const jellyfin = sync.jellyfin ?? {};
  const map = jellyfin.user_map ?? {};
  const setPath = setViewingSyncPath;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-4">
            <div>
              <CardTitle>
                Viewing Sync
                <OverrideMarker path={["viewing_sync", "enabled"]} />
              </CardTitle>
              <CardDescription>
                Read what your users played in Jellyfin. MiraMedia never changes Jellyfin.
              </CardDescription>
            </div>
            <Switch
              aria-label="Viewing Sync"
              checked={sync.enabled ?? false}
              onCheckedChange={(v) => setPath(["enabled"], v)}
            />
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <PolicySection
            title="Write to MiraMedia"
            description="With both options off, a run only stores proposals and changes nothing. After you turn on an option, the next run reads all plays again."
          >
            <PolicySwitchRow
              path={["viewing_sync", "apply_progress"]}
              label="Import playback positions"
              description="Show titles from Jellyfin in Continue Watching. A newer position in MiraMedia stays."
              checked={sync.apply_progress ?? false}
              setPath={setPath}
              framed={false}
            />
            <PolicySwitchRow
              path={["viewing_sync", "apply_watched"]}
              label="Import watched titles"
              description="Mark titles as watched. A state that a user set by hand stays. Prune can then select these titles, but it waits the full time first."
              checked={sync.apply_watched ?? false}
              setPath={setPath}
              framed={false}
            />
          </PolicySection>

          <PolicySection
            title="Jellyfin"
            description="Use an API key of the server. Jellyfin has no read-only keys, so keep it private."
            action={<TestButton integration="jellyfin" getConfig={() => ({ ...jellyfin })} />}
          >
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label htmlFor="viewing-sync-url">
                  URL
                  <OverrideMarker path={["viewing_sync", "jellyfin", "url"]} />
                </Label>
                <Input
                  id="viewing-sync-url"
                  value={jellyfin.url ?? ""}
                  onChange={(e) => setPath(["jellyfin", "url"], e.target.value)}
                  placeholder="http://jellyfin:8096"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="viewing-sync-key">
                  API Key
                  <OverrideMarker path={["viewing_sync", "jellyfin", "api_key"]} />
                </Label>
                <SecretInput
                  id="viewing-sync-key"
                  value={jellyfin.api_key ?? ""}
                  onValueChange={(v) => setPath(["jellyfin", "api_key"], v)}
                />
              </div>
              <PolicyField
                path={["viewing_sync", "poll_interval_minutes"]}
                label="Interval (minutes)"
                value={sync.poll_interval_minutes ?? 60}
                setPath={setPath}
                min={1}
                description="From 60 minutes, the interval is rounded down to full hours."
              />
              <PolicyField
                path={["viewing_sync", "retention_days"]}
                label="Keep results (days)"
                value={sync.retention_days ?? 14}
                setPath={setPath}
                description="0 keeps the results for 180 days."
              />
            </div>
            <PolicySwitchRow
              path={["viewing_sync", "jellyfin", "allow_private_network"]}
              label="Allow a private address"
              description="Permit an address in your own network."
              checked={jellyfin.allow_private_network ?? true}
              setPath={setPath}
              framed={false}
            />
            <PolicySwitchRow
              path={["viewing_sync", "jellyfin", "allow_insecure_transport"]}
              label="Allow HTTP"
              description="Without HTTPS, other devices in the network can read the API key."
              checked={jellyfin.allow_insecure_transport ?? true}
              setPath={setPath}
              framed={false}
            />
          </PolicySection>

          <UserMap
            map={map}
            canLoad={Boolean(jellyfin.url && jellyfin.api_key) && !dirty}
            setUser={(id, user) => setPath(["jellyfin", "user_map", id], user)}
          />
        </CardContent>
      </Card>
      <ViewingSyncResults canRun={(sync.enabled ?? false) && !dirty} />
    </div>
  );
}

function UserMap({
  map,
  canLoad,
  setUser,
}: {
  map: Record<string, string>;
  canLoad: boolean;
  setUser: (jellyfinId: string, userId: string) => void;
}) {
  const users = useQuery({
    queryKey: ["users", "all"],
    queryFn: async ({ signal }) => (await getAllUsers({ signal })) ?? [],
  });
  const external = useQuery({
    queryKey: qk.viewingSync.users(),
    queryFn: ({ signal }) => listJellyfinUsers({ signal }),
    enabled: false,
    retry: false,
  });
  const rows = mappableUsers(map, external.data ?? []);
  const email = (id: string) =>
    id === NOT_MAPPED ? "Not synced" : (users.data?.find((u) => u.id === id)?.email ?? id);

  return (
    <PolicySection
      title="Users"
      description="Select the MiraMedia account of each Jellyfin user. Each account can belong to one Jellyfin user only."
      action={
        <Button
          variant="outline"
          size="sm"
          disabled={!canLoad || external.isFetching}
          onClick={() => void external.refetch()}
        >
          Load users
        </Button>
      }
    >
      {external.isError && (
        <p role="alert" className="text-sm">
          {apiErrorDetail(external.error, "The Jellyfin users could not be loaded.")}
        </p>
      )}
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          Save the URL and the API key, then select Load users.
        </p>
      ) : (
        <ul className="divide-y text-sm">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span className="min-w-0 break-all">
                {row.name ?? <span className="text-muted-foreground">{row.id}</span>}
              </span>
              <Select
                value={map[row.id] || NOT_MAPPED}
                onValueChange={(v) => setUser(row.id, v === NOT_MAPPED ? "" : String(v))}
              >
                <SelectTrigger
                  className="w-full sm:w-64"
                  aria-label={`Account of ${row.name ?? row.id}`}
                >
                  <SelectValue>{(v: string) => email(v)}</SelectValue>
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NOT_MAPPED}>Not synced</SelectItem>
                  {(users.data ?? []).map((user) => (
                    <SelectItem key={user.id} value={user.id}>
                      {user.email}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </li>
          ))}
        </ul>
      )}
    </PolicySection>
  );
}
