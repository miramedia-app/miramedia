"use client";

import * as React from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useQualityCodecOptions } from "@/hooks/use-quality-codec-options";
import { SecretInput } from "@/components/ui/secret-input";
import { TestButton } from "@/components/ui/test-button";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

const CLIENTS = ["qbittorrent", "transmission", "sabnzbd"] as const;
type Client = (typeof CLIENTS)[number];

const WEBHOOK_PATH = "/api/v1/torrents/client-finished";

const TRAILING_SLASHES = /\/+$/;
const LEADING_SLASHES = /^\/+/;

function clientLabel(c: Client): string {
  return c === "qbittorrent" ? "qBittorrent" : c === "transmission" ? "Transmission" : "SABnzbd";
}

export function TorrentsTab({
  misc,
  setMiscPath,
  torrents,
  setTorrentsPath,
}: {
  misc: AnyObj;
  setMiscPath: SetPath;
  torrents: AnyObj;
  setTorrentsPath: SetPath;
}) {
  const m = misc;
  const qualityNames = (useQualityCodecOptions().data?.qualityOptions ?? []).flatMap((o) =>
    o.enabled !== false ? [o.name] : [],
  );
  const tor = torrents;
  // The static export has no window, so the origin is read after the mount.
  const [origin, setOrigin] = React.useState("");
  React.useEffect(() => setOrigin(window.location.origin), []);
  const native = (tor.native as AnyObj | undefined) ?? {};

  const base = String(m.torrent_directory ?? "");
  const baseTrimmed = base.replace(TRAILING_SLASHES, "");
  const splitSuffix = (stored: string): string => {
    if (!stored) return "";
    if (!baseTrimmed) return stored;
    if (stored === baseTrimmed) return "";
    const prefix = baseTrimmed + "/";
    return stored.startsWith(prefix) ? stored.slice(prefix.length) : stored;
  };
  const joinSuffix = (suffix: string): string => {
    const cleaned = suffix.replace(LEADING_SLASHES, "").replace(TRAILING_SLASHES, "");
    if (!cleaned) return "";
    if (!baseTrimmed) return cleaned;
    return `${baseTrimmed}/${cleaned}`;
  };
  const completedStored = String(m.completed_torrent_path ?? "");
  const incompleteStored = String(m.incomplete_torrent_path ?? "");
  const completedOutOfBase =
    !!completedStored &&
    !!baseTrimmed &&
    completedStored !== baseTrimmed &&
    !completedStored.startsWith(baseTrimmed + "/");
  const incompleteOutOfBase =
    !!incompleteStored &&
    !!baseTrimmed &&
    incompleteStored !== baseTrimmed &&
    !incompleteStored.startsWith(baseTrimmed + "/");
  const basePrefix = baseTrimmed ? `${baseTrimmed}/` : "";

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Torrent Settings</CardTitle>
          <CardDescription>
            Storage, auto-download, and post-import behavior shared across all clients.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <Label>
              Completed Downloads
              <OverrideMarker path={["misc", "completed_torrent_path"]} />
            </Label>
            <div className="flex items-stretch overflow-hidden rounded-md border">
              <span className="flex max-w-[60%] items-center overflow-hidden bg-muted px-3 text-sm text-ellipsis whitespace-nowrap text-muted-foreground">
                {basePrefix || "(set Torrents Directory)"}
              </span>
              <Input
                aria-label="Completed Downloads"
                value={splitSuffix(completedStored)}
                onChange={(e) =>
                  setMiscPath(["completed_torrent_path"], joinSuffix(e.target.value))
                }
                placeholder="(empty = base only)"
                className="flex-1 rounded-none border-0 focus-visible:ring-0 focus-visible:ring-offset-0"
              />
            </div>
            <p className="text-xs text-muted-foreground">
              Where finished downloads live and MiraMedia imports from. Must match the save path
              your external client (qBit/Transmission/SAB) writes finished torrents to. Base path is
              the Torrents Directory configured on the General tab.
              {completedOutOfBase && (
                <>
                  {" "}
                  <span className="text-warning">
                    Current value is outside the base; clear it to reset.
                  </span>
                </>
              )}
            </p>
          </div>
          <div className="space-y-2">
            <Label>
              Incomplete Downloads (optional)
              <OverrideMarker path={["misc", "incomplete_torrent_path"]} />
            </Label>
            <div className="flex items-stretch overflow-hidden rounded-md border">
              <span className="flex max-w-[60%] items-center overflow-hidden bg-muted px-3 text-sm text-ellipsis whitespace-nowrap text-muted-foreground">
                {basePrefix || "(set Torrents Directory)"}
              </span>
              <Input
                aria-label="Incomplete Downloads (optional)"
                value={splitSuffix(incompleteStored)}
                onChange={(e) =>
                  setMiscPath(["incomplete_torrent_path"], joinSuffix(e.target.value))
                }
                placeholder="incomplete (empty = no split)"
                className="flex-1 rounded-none border-0 focus-visible:ring-0 focus-visible:ring-offset-0"
              />
            </div>
            <p className="text-xs text-muted-foreground">
              In-progress downloads land here. Used by the native client; external clients have
              their own incomplete folder setting. Leave empty to skip the split.
              {incompleteOutOfBase && (
                <>
                  {" "}
                  <span className="text-warning">
                    Current value is outside the base; clear it to reset.
                  </span>
                </>
              )}
            </p>
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label>
                Cleanup after import
                <OverrideMarker path={["misc", "cleanup_after_import"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Remove torrents from the client after successful hardlink/import.
              </p>
            </div>
            <Switch
              aria-label="Cleanup after import"
              checked={Boolean(m.cleanup_after_import)}
              onCheckedChange={(v) => setMiscPath(["cleanup_after_import"], v)}
            />
          </div>
          <div className="flex items-center justify-between gap-4 rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label htmlFor="skip-unneeded-files">
                Skip unneeded files
                <OverrideMarker path={["torrents", "skip_unneeded_files"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Download only videos, subtitles, and archives. Samples, images, text files, and
                programs stay out. A private tracker can count such a download as incomplete.
              </p>
            </div>
            <Switch
              id="skip-unneeded-files"
              checked={Boolean(tor.skip_unneeded_files)}
              onCheckedChange={(v) => setTorrentsPath(["skip_unneeded_files"], v)}
            />
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label>
                Continuous download
                <OverrideMarker path={["misc", "continuous_download"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Auto-fetch missing episodes/movies on a schedule.
              </p>
            </div>
            <Switch
              aria-label="Continuous download"
              checked={Boolean(m.continuous_download)}
              onCheckedChange={(v) => setMiscPath(["continuous_download"], v)}
            />
          </div>
          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label htmlFor="misc-quality-upgrades">
                  Movie quality upgrades
                  <OverrideMarker path={["misc", "quality_upgrades"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Search for a better resolution of a movie that has a file. The old file stays.
                  Needs continuous download.
                </p>
              </div>
              <Switch
                id="misc-quality-upgrades"
                checked={Boolean(m.quality_upgrades)}
                onCheckedChange={(v) => setMiscPath(["quality_upgrades"], v)}
              />
            </div>
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label htmlFor="misc-episode-quality-upgrades">
                  Episode quality upgrades
                  <OverrideMarker path={["misc", "episode_quality_upgrades"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Search for a better single-episode release of an episode that has a file. The old
                  file stays. A title can have its own rule.
                </p>
              </div>
              <Switch
                id="misc-episode-quality-upgrades"
                checked={Boolean(m.episode_quality_upgrades)}
                onCheckedChange={(v) => setMiscPath(["episode_quality_upgrades"], v)}
              />
            </div>
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label htmlFor="misc-quality-upgrades-codec-hdr">
                  Upgrade codec and HDR
                  <OverrideMarker path={["misc", "quality_upgrades_codec_hdr"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  At the same resolution, also prefer HDR and then H.265 or AV1.
                </p>
              </div>
              <Switch
                id="misc-quality-upgrades-codec-hdr"
                checked={Boolean(m.quality_upgrades_codec_hdr)}
                onCheckedChange={(v) => setMiscPath(["quality_upgrades_codec_hdr"], v)}
              />
            </div>
            {m.quality_upgrades || m.episode_quality_upgrades ? (
              <div className="space-y-2">
                <Label htmlFor="misc-upgrade-until">
                  Upgrade until
                  <OverrideMarker path={["misc", "upgrade_until_quality"]} />
                </Label>
                <Select
                  value={String(m.upgrade_until_quality ?? "")}
                  onValueChange={(v) => setMiscPath(["upgrade_until_quality"], v ?? "")}
                >
                  <SelectTrigger id="misc-upgrade-until" className="w-full md:w-72">
                    <SelectValue>{(v) => v || "First enabled quality option"}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="">First enabled quality option</SelectItem>
                    {qualityNames.map((name) => (
                      <SelectItem key={name} value={name}>
                        {name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label htmlFor="misc-replace-lost-files">
                Replace lost files
                <OverrideMarker path={["misc", "replace_lost_files"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Search again when an imported file is not on the disk any more. Block and replace a
                download when no file matches after 5 import attempts. Needs continuous download.
              </p>
            </div>
            <Switch
              id="misc-replace-lost-files"
              checked={Boolean(m.replace_lost_files)}
              onCheckedChange={(v) => setMiscPath(["replace_lost_files"], v)}
            />
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label>
                Auto-download specials
                <OverrideMarker path={["misc", "download_specials"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Search and download Season 0 specials.
              </p>
            </div>
            <Switch
              aria-label="Auto-download specials"
              checked={Boolean(m.download_specials)}
              onCheckedChange={(v) => setMiscPath(["download_specials"], v)}
            />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Auto-download interval (hours)"
              path={["misc", "auto_download_interval_hours"]}
              section={misc}
              set={setMiscPath}
              min={1}
            />
            <NumberField
              label="Background import sweep (minutes)"
              path={["misc", "import_sweep_interval_minutes"]}
              section={misc}
              set={setMiscPath}
              min={1}
              hint="How often finished torrents are re-checked for import in the background. Manual import is unchanged. Reschedules without a restart."
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="torrents-webhook">
              Webhook secret
              <OverrideMarker path={["torrents", "webhook_secret"]} />
            </Label>
            <SecretInput
              id="torrents-webhook"
              value={String(tor.webhook_secret ?? "")}
              onValueChange={(v) => setTorrentsPath(["webhook_secret"], v)}
            />
            <p className="text-xs text-muted-foreground">
              Optional, 16 to 200 characters. MiraMedia looks for finished downloads each minute. An
              external client can start this check at once with a POST request to{" "}
              <code className="break-all">
                {origin}
                {WEBHOOK_PATH}
              </code>{" "}
              and the secret in the header X-MiraMedia-Secret.
            </p>
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label>
                File integrity audit
                <OverrideMarker path={["misc", "integrity_check_enabled"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Store SHA1 hashes on import and periodically verify files on disk.
              </p>
            </div>
            <Switch
              aria-label="File integrity audit"
              checked={Boolean(m.integrity_check_enabled)}
              onCheckedChange={(v) => setMiscPath(["integrity_check_enabled"], v)}
            />
          </div>
          {Boolean(m.integrity_check_enabled) && (
            <div className="grid gap-4 md:grid-cols-2">
              <NumberField
                label="Integrity audit interval (hours)"
                path={["misc", "integrity_check_interval_hours"]}
                section={misc}
                set={setMiscPath}
                min={1}
              />
            </div>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>
              Native Torrents
              <OverrideMarker path={["torrents", "native", "enabled"]} />
            </CardTitle>
            <Switch
              aria-label="Native Torrents"
              checked={Boolean(native.enabled)}
              onCheckedChange={(v) => setTorrentsPath(["native", "enabled"], v)}
            />
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Max Download Rate (KB/s, 0 = unlimited)"
              path={["torrents", "native", "max_download_rate"]}
              section={torrents}
              set={setTorrentsPath}
              min={0}
            />
            <NumberField
              label="Max Upload Rate (KB/s, 0 = unlimited)"
              path={["torrents", "native", "max_upload_rate"]}
              section={torrents}
              set={setTorrentsPath}
              min={0}
            />
          </div>
        </CardContent>
      </Card>

      {CLIENTS.map((client) => {
        const cfg = (tor[client] as AnyObj | undefined) ?? {};
        const isQbit = client === "qbittorrent";
        const isTrans = client === "transmission";
        const isSab = client === "sabnzbd";
        return (
          <Card key={client}>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle>
                  {clientLabel(client)}
                  <OverrideMarker path={["torrents", client, "enabled"]} />
                </CardTitle>
                <div className="flex items-center gap-2">
                  <TestButton integration={client} getConfig={() => cfg} />
                  <Switch
                    aria-label={clientLabel(client)}
                    checked={Boolean(cfg.enabled)}
                    onCheckedChange={(v) => setTorrentsPath([client, "enabled"], v)}
                  />
                </div>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
                <div className="space-y-2">
                  <Label>
                    Host
                    <OverrideMarker path={["torrents", client, "host"]} />
                  </Label>
                  <Input
                    aria-label="Host"
                    value={String(cfg.host ?? "")}
                    onChange={(e) => setTorrentsPath([client, "host"], e.target.value)}
                  />
                </div>
                <NumberField
                  label="Port"
                  path={["torrents", client, "port"]}
                  section={torrents}
                  set={setTorrentsPath}
                  min={1}
                  max={65535}
                />
                {!isSab && (
                  <>
                    <div className="space-y-2">
                      <Label>
                        Username
                        <OverrideMarker path={["torrents", client, "username"]} />
                      </Label>
                      <Input
                        aria-label="Username"
                        value={String(cfg.username ?? "")}
                        onChange={(e) => setTorrentsPath([client, "username"], e.target.value)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label>
                        Password
                        <OverrideMarker path={["torrents", client, "password"]} />
                      </Label>
                      <SecretInput
                        aria-label="Password"
                        value={String(cfg.password ?? "")}
                        onValueChange={(v) => setTorrentsPath([client, "password"], v)}
                      />
                    </div>
                  </>
                )}
                {isQbit && (
                  <>
                    <div className="space-y-2">
                      <Label>
                        Category Name
                        <OverrideMarker path={["torrents", client, "category_name"]} />
                      </Label>
                      <Input
                        aria-label="Category Name"
                        value={String(cfg.category_name ?? "")}
                        onChange={(e) => setTorrentsPath([client, "category_name"], e.target.value)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label>
                        Category Save Path
                        <OverrideMarker path={["torrents", client, "category_save_path"]} />
                      </Label>
                      <Input
                        aria-label="Category Save Path"
                        value={String(cfg.category_save_path ?? "")}
                        onChange={(e) =>
                          setTorrentsPath([client, "category_save_path"], e.target.value)
                        }
                      />
                    </div>
                  </>
                )}
                {isTrans && (
                  <div className="space-y-2">
                    <Label>
                      RPC Path
                      <OverrideMarker path={["torrents", client, "path"]} />
                    </Label>
                    <Input
                      aria-label="RPC Path"
                      value={String(cfg.path ?? "")}
                      onChange={(e) => setTorrentsPath([client, "path"], e.target.value)}
                    />
                  </div>
                )}
                {isSab && (
                  <>
                    <div className="space-y-2">
                      <Label>
                        API Key
                        <OverrideMarker path={["torrents", client, "api_key"]} />
                      </Label>
                      <SecretInput
                        aria-label="API Key"
                        value={String(cfg.api_key ?? "")}
                        onValueChange={(v) => setTorrentsPath([client, "api_key"], v)}
                      />
                    </div>
                    <div className="space-y-2">
                      <Label>
                        Base Path
                        <OverrideMarker path={["torrents", client, "base_path"]} />
                      </Label>
                      <Input
                        aria-label="Base Path"
                        value={String(cfg.base_path ?? "")}
                        onChange={(e) => setTorrentsPath([client, "base_path"], e.target.value)}
                      />
                    </div>
                  </>
                )}
              </div>
              {isTrans && (
                <div className="flex items-center gap-2">
                  <Switch
                    aria-label="HTTPS"
                    checked={Boolean(cfg.https_enabled)}
                    onCheckedChange={(v) => setTorrentsPath([client, "https_enabled"], v)}
                  />
                  <Label>
                    HTTPS <OverrideMarker path={["torrents", client, "https_enabled"]} />
                  </Label>
                </div>
              )}
            </CardContent>
          </Card>
        );
      })}
    </div>
  );
}
