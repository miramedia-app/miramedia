"use client";

import * as React from "react";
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
const SERVERS = { jellyfin: "Jellyfin", emby: "Emby" };
const WEBHOOK_PATH = "/api/v1/viewing-sync/webhook";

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
  const server = jellyfin.server ?? "jellyfin";
  const serverName = SERVERS[server];
  // The static export has no window, so the origin is read after the mount.
  const [origin, setOrigin] = React.useState("");
  React.useEffect(() => setOrigin(window.location.origin), []);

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
                Read what your users played in Jellyfin, Emby, or Trakt.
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
            description="With both options off, a run only stores proposals and changes nothing in MiraMedia. After you turn on an option, the next run reads all plays again."
          >
            <PolicySwitchRow
              path={["viewing_sync", "apply_progress"]}
              label="Import playback positions"
              description="Show titles that a user started elsewhere in Continue Watching. A newer position in MiraMedia stays."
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
            title="Jellyfin or Emby"
            description="Use an API key of the server. The servers have no read-only keys, so keep it private."
            action={<TestButton integration="jellyfin" getConfig={() => ({ ...jellyfin })} />}
          >
            <div className="grid gap-4 md:grid-cols-2">
              <PolicyField
                path={["viewing_sync", "jellyfin", "server"]}
                label="Server"
                value={server}
                setPath={setPath}
                options={Object.keys(SERVERS)}
                optionLabels={SERVERS}
              />
              <div className="space-y-2">
                <Label htmlFor="viewing-sync-url">
                  URL
                  <OverrideMarker path={["viewing_sync", "jellyfin", "url"]} />
                </Label>
                <Input
                  id="viewing-sync-url"
                  value={jellyfin.url ?? ""}
                  onChange={(e) => setPath(["jellyfin", "url"], e.target.value)}
                  placeholder={`http://${server}:8096`}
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
            <PolicySwitchRow
              path={["viewing_sync", "push_plays"]}
              label="Send plays to the server"
              description={`Write watched titles and playback positions from MiraMedia into ${serverName}. A newer play in ${serverName} stays. MiraMedia never marks a title as unplayed there.`}
              checked={sync.push_plays ?? false}
              setPath={setPath}
              framed={false}
            />
            <div className="space-y-2">
              <Label htmlFor="viewing-sync-webhook">
                Webhook secret
                <OverrideMarker path={["viewing_sync", "jellyfin", "webhook_secret"]} />
              </Label>
              <SecretInput
                id="viewing-sync-webhook"
                value={jellyfin.webhook_secret ?? ""}
                onValueChange={(v) => setPath(["jellyfin", "webhook_secret"], v)}
              />
              <p className="text-xs text-muted-foreground">
                Optional, 16 to 200 characters. {serverName} can then start a run after each play.
                Send its messages to{" "}
                <code className="break-all">
                  {origin}
                  {WEBHOOK_PATH}
                  {server === "emby" && "?secret=…"}
                </code>
                {server === "emby" ? "." : " with the secret in the header X-MiraMedia-Secret."}
              </p>
            </div>
          </PolicySection>

          <PolicySection
            title="Trakt"
            description="Each user connects an own Trakt account in My Account. MiraMedia only reads it."
          >
            <PolicyField
              path={["viewing_sync", "trakt", "client_id"]}
              label="Client ID"
              value={sync.trakt?.client_id ?? ""}
              setPath={setPath}
              description="Create an application at trakt.tv/oauth/applications and copy its client ID. Leave it empty to turn Trakt off."
            />
          </PolicySection>

          <UserMap
            serverName={serverName}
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
  serverName,
  map,
  canLoad,
  setUser,
}: {
  serverName: string;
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
      description={`Select the MiraMedia account of each ${serverName} user. Each account can belong to one ${serverName} user only.`}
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
          {apiErrorDetail(external.error, `The ${serverName} users could not be loaded.`)}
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
