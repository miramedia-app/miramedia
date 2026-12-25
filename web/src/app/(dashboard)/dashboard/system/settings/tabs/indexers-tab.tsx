"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { SecretInput } from "@/components/ui/secret-input";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

function PrivateNetworkSwitch({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div className="space-y-1">
        <p className="text-sm font-medium">{label}</p>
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
  const m = misc;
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
            <div className="space-y-2">
              <Label>
                Search result cache retention (days)
                <OverrideMarker path={["misc", "indexer_query_result_retention_days"]} />
              </Label>
              <Input
                type="number"
                min={1}
                value={Number(m.indexer_query_result_retention_days ?? "") || ""}
                onChange={(e) =>
                  setMiscPath(["indexer_query_result_retention_days"], Number(e.target.value) || 0)
                }
                placeholder="7"
              />
              <p className="text-xs text-muted-foreground">
                Purges stale rows from the indexer query cache nightly. Lower values save database
                space; search re-fetches from indexers when needed.
              </p>
            </div>
            <div className="space-y-2">
              <Label>
                Timeout (seconds)
                <OverrideMarker path={["indexers", "timeout_seconds"]} />
              </Label>
              <Input
                type="number"
                min={1}
                value={Number(ind.timeout_seconds ?? "") || ""}
                onChange={(e) => setIndexersPath(["timeout_seconds"], Number(e.target.value) || 0)}
                placeholder="60"
              />
              <p className="text-xs text-muted-foreground">
                HTTP timeout shared by Prowlarr, Jackett, and the native indexer.
              </p>
            </div>
          </div>
        </CardContent>
      </Card>

      <div className="space-y-4">
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle>Native Indexers</CardTitle>
              <Switch
                checked={Boolean(native.enabled)}
                onCheckedChange={(v) => setIndexersPath(["native", "enabled"], v)}
              />
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label>Max Concurrent Searches</Label>
                <Input
                  type="number"
                  value={Number(native.max_concurrent_searches ?? "") || ""}
                  onChange={(e) =>
                    setIndexersPath(
                      ["native", "max_concurrent_searches"],
                      Number(e.target.value) || 0,
                    )
                  }
                />
              </div>
            </div>
            <PrivateNetworkSwitch
              label="Torrent files on a private network"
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
                  <CardTitle>{name}</CardTitle>
                  <Switch
                    checked={Boolean(cfg.enabled)}
                    onCheckedChange={(v) => setIndexersPath([provider, "enabled"], v)}
                  />
                </div>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-2">
                    <Label>URL</Label>
                    <Input
                      value={String(cfg.url ?? "")}
                      onChange={(e) => setIndexersPath([provider, "url"], e.target.value)}
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>API Key</Label>
                    <SecretInput
                      value={String(cfg.api_key ?? "")}
                      onValueChange={(v) => setIndexersPath([provider, "api_key"], v)}
                    />
                  </div>
                </div>
                <PrivateNetworkSwitch
                  label={`${name} on a private network`}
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
