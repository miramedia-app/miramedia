"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { SecretInput } from "@/components/ui/secret-input";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

function SettingSwitch({
  label,
  path,
  hint,
  checked,
  onChange,
}: {
  label: string;
  path: string[];
  hint: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div className="space-y-1">
        <p className="text-sm font-medium">
          {label}
          <OverrideMarker path={path} />
        </p>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      <Switch aria-label={label} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}

export function IndexersTab({
  indexers,
  setIndexersPath,
  misc,
  setMiscPath,
}: {
  indexers: AnyObj;
  setIndexersPath: SetPath;
  misc: AnyObj;
  setMiscPath: SetPath;
}) {
  const ind = indexers;
  const native = (ind.native as AnyObj | undefined) ?? {};
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Indexer Settings</CardTitle>
          <CardDescription>Shared settings applied to all indexer providers.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Search result cache retention (days)"
              path={["misc", "indexer_query_result_retention_days"]}
              section={misc}
              set={setMiscPath}
              min={0}
              hint="Purges stale rows from the indexer query cache nightly. Lower values save database space; search re-fetches from indexers when needed. 0 keeps all rows."
            />
            <NumberField
              label="Timeout (seconds)"
              path={["indexers", "timeout_seconds"]}
              section={indexers}
              set={setIndexersPath}
              min={1}
              hint="HTTP timeout shared by Prowlarr, Jackett, and the native indexer."
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Release Feeds</CardTitle>
          <CardDescription>
            Read the newest releases of the indexers and compare them with the library. The results
            are on the Release Feeds tab of the Status page.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <SettingSwitch
            label="Read release feeds"
            path={["misc", "release_feeds_enabled"]}
            hint="Off by default. Without the next switch, MiraMedia only records what it would do."
            checked={Boolean(misc.release_feeds_enabled)}
            onChange={(v) => setMiscPath(["release_feeds_enabled"], v)}
          />
          {misc.release_feeds_enabled ? (
            <>
              <SettingSwitch
                label="Search at once for a match"
                path={["misc", "release_feeds_start_downloads"]}
                hint="Starts the automatic search of the title when a feed shows a suitable release. The search can download, with the same rules as the scheduled search. Applies only to titles with continuous download."
                checked={Boolean(misc.release_feeds_start_downloads)}
                onChange={(v) => setMiscPath(["release_feeds_start_downloads"], v)}
              />
              <div className="grid gap-4 md:grid-cols-2">
                <NumberField
                  label="Read interval (minutes)"
                  path={["misc", "release_feeds_poll_interval_minutes"]}
                  section={misc}
                  set={setMiscPath}
                  min={1}
                  hint="How often each feed is read. A feed that fails waits longer."
                />
                <NumberField
                  label="Maximum age (days)"
                  path={["misc", "release_feeds_maxage_days"]}
                  section={misc}
                  set={setMiscPath}
                  min={1}
                  hint="Older releases are ignored."
                />
              </div>
            </>
          ) : null}
        </CardContent>
      </Card>

      <div className="space-y-4">
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>
                Native Indexers
                <OverrideMarker path={["indexers", "native", "enabled"]} />
              </CardTitle>
              <Switch
                aria-label="Native Indexers"
                checked={Boolean(native.enabled)}
                onCheckedChange={(v) => setIndexersPath(["native", "enabled"], v)}
              />
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <NumberField
                label="Max Concurrent Searches"
                path={["indexers", "native", "max_concurrent_searches"]}
                section={indexers}
                set={setIndexersPath}
                min={1}
              />
            </div>
            <SettingSwitch
              label="Local release catalog"
              path={["indexers", "native", "release_catalog"]}
              hint="Keep public release details for up to seven days. Search shows read-only matches from the last 24 hours while it checks sites."
              checked={Boolean(native.release_catalog)}
              onChange={(v) => setIndexersPath(["native", "release_catalog"], v)}
            />
            {native.release_catalog ? (
              <SettingSwitch
                label="Index video file names"
                path={["indexers", "native", "catalog_file_names"]}
                hint="Include up to 20 video names from each inspected public release in local searches. Directory paths stay private."
                checked={Boolean(native.catalog_file_names)}
                onChange={(v) => setIndexersPath(["native", "catalog_file_names"], v)}
              />
            ) : null}
            <SettingSwitch
              label="Torrent files on a private network"
              path={["indexers", "native", "allow_private_network"]}
              hint="Permit torrent files from each private address that a site names. Turn this on only when you trust all sites, for example for a Torznab server on your network."
              checked={Boolean(native.allow_private_network)}
              onChange={(v) => setIndexersPath(["native", "allow_private_network"], v)}
            />
          </CardContent>
        </Card>

        {(["prowlarr", "jackett"] as const).map((provider) => {
          const cfg = (ind[provider] as AnyObj | undefined) ?? {};
          const name = provider === "prowlarr" ? "Prowlarr" : "Jackett";
          return (
            <Card key={provider}>
              <CardHeader>
                <div className="flex items-center justify-between">
                  <CardTitle>
                    {name}
                    <OverrideMarker path={["indexers", provider, "enabled"]} />
                  </CardTitle>
                  <Switch
                    aria-label={name}
                    checked={Boolean(cfg.enabled)}
                    onCheckedChange={(v) => setIndexersPath([provider, "enabled"], v)}
                  />
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-2">
                    <Label>
                      URL
                      <OverrideMarker path={["indexers", provider, "url"]} />
                    </Label>
                    <Input
                      aria-label="URL"
                      value={String(cfg.url ?? "")}
                      onChange={(e) => setIndexersPath([provider, "url"], e.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>
                      API Key
                      <OverrideMarker path={["indexers", provider, "api_key"]} />
                    </Label>
                    <SecretInput
                      aria-label="API Key"
                      value={String(cfg.api_key ?? "")}
                      onValueChange={(v) => setIndexersPath([provider, "api_key"], v)}
                    />
                  </div>
                </div>
                <SettingSwitch
                  label={`${name} on a private network`}
                  path={["indexers", provider, "allow_private_network"]}
                  hint={`Permit torrent files from the ${name} address when it is private. Other private addresses stay blocked.`}
                  checked={Boolean(cfg.allow_private_network)}
                  onChange={(v) => setIndexersPath([provider, "allow_private_network"], v)}
                />
              </CardContent>
            </Card>
          );
        })}
      </div>
    </div>
  );
}
