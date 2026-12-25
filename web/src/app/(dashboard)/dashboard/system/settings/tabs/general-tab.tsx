"use client";

import * as React from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SecretInput } from "@/components/ui/secret-input";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import {
  Combobox,
  ComboboxContent,
  ComboboxEmpty,
  ComboboxInput,
  ComboboxItem,
  ComboboxList,
  ComboboxTrigger,
} from "@/components/ui/combobox";
import { SECRET_MASK, secretInputDisplayValue } from "@/lib/secret-mask";
import { cn } from "@/lib/utils";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import { csvToArray, type AnyObj, type SetPath } from "../_shared";

// IANA zones straight from the browser's Intl DB — no bundled list to age out.
// Guarded because Intl.supportedValuesOf is not in every runtime's typings.
const supportedTimeZones = (
  Intl as typeof Intl & { supportedValuesOf?: (key: "timeZone") => string[] }
).supportedValuesOf;
const TIMEZONES: string[] =
  typeof supportedTimeZones === "function" ? supportedTimeZones("timeZone") : [];

const SERVER_DEFAULT_LABEL = "Server Default";
const TIMEZONE_ITEMS = [SERVER_DEFAULT_LABEL, ...TIMEZONES];

/** Searchable IANA timezone picker. Empty value = use the server's zone. */
function TimezoneCombobox({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Combobox
      items={TIMEZONE_ITEMS}
      value={value || SERVER_DEFAULT_LABEL}
      onValueChange={(next) => {
        if (next) onChange(next === SERVER_DEFAULT_LABEL ? "" : next);
      }}
      autoHighlight
    >
      <ComboboxTrigger
        aria-label={`Timezone: ${value || SERVER_DEFAULT_LABEL}`}
        render={<Button variant="outline" className="w-full justify-between font-normal" />}
      >
        <span className={cn("truncate", !value && "text-muted-foreground")}>
          {value || SERVER_DEFAULT_LABEL}
        </span>
      </ComboboxTrigger>
      <ComboboxContent aria-label="Timezone">
        <ComboboxInput showTrigger={false} placeholder="Search timezone..." />
        <ComboboxEmpty>No timezone found.</ComboboxEmpty>
        <ComboboxList>
          {(tz: string) => (
            <ComboboxItem key={tz} value={tz}>
              {tz}
            </ComboboxItem>
          )}
        </ComboboxList>
      </ComboboxContent>
    </Combobox>
  );
}

const CF_SOLVERS = [
  [
    "native",
    "Native",
    "Runs Chromium on this host. Default — but a GPU-less NAS reports SwiftShader WebGL and gets flagged almost everywhere.",
  ],
  [
    "remote",
    "Remote",
    "Attach to a Chrome you run on a machine with a real GPU. Best free fix: real WebGL fingerprint = looks like a real device.",
  ],
  [
    "byparr",
    "Byparr",
    "Camoufox-based sidecar container. Highest open-source Turnstile success rate in 2026.",
  ],
  ["flaresolverr", "FlareSolverr", "Classic undetected-chromedriver sidecar container."],
  [
    "browser_run",
    "Browser Run",
    "Hosted real Chrome in Cloudflare's infra. Free tier: 10 min/day, 3 concurrent.",
  ],
  [
    "firecrawl",
    "Firecrawl",
    "Managed scrape API with built-in stealth. Free tier: 500 lifetime credits.",
  ],
] as const;

const STORAGE_PATHS = [
  ["image_directory", "Image Directory"],
  ["torrent_directory", "Torrents Directory"],
] as const;

export function GeneralTab({
  misc,
  setMiscPath,
  cloudflare,
  setCloudflarePath,
}: {
  misc: AnyObj;
  setMiscPath: SetPath;
  cloudflare: AnyObj;
  setCloudflarePath: SetPath;
}) {
  const m = misc;
  const cf = cloudflare;
  const solver = String(cf.solver ?? "native") || "native";
  const isExternal = ["byparr", "flaresolverr", "browser_run", "firecrawl"].includes(solver);
  const remote = (cf.remote ?? {}) as AnyObj;
  const byparr = (cf.byparr ?? {}) as AnyObj;
  const flaresolverr = (cf.flaresolverr ?? {}) as AnyObj;
  const browserRun = (cf.browser_run ?? {}) as AnyObj;
  const firecrawl = (cf.firecrawl ?? {}) as AnyObj;
  // Masked only when the address has credentials, so this is not a SecretInput.
  const proxy = String(cf.proxy ?? "");
  const cfNum = (k: string, d: number) => Number(cf[k] ?? d) || d;
  const cfLaunch = cfNum("browser_launch_timeout_seconds", 240);
  const cfPageLoad = cfNum("page_load_timeout_seconds", 150);
  const cfChallenge = cfNum("challenge_wait_seconds", 10);
  const cfSolve = cfNum("solve_timeout_seconds", 180);
  const cfTotal = cfLaunch + cfPageLoad + cfChallenge + cfSolve;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>General Settings</CardTitle>
          <CardDescription>
            App-wide configuration: public URL, allowed origins, retention, and developer mode.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                Frontend URL
                <OverrideMarker path={["misc", "frontend_url"]} />
              </Label>
              <Input
                aria-label="Frontend URL"
                value={String(m.frontend_url ?? "")}
                onChange={(e) => setMiscPath(["frontend_url"], e.target.value)}
                placeholder="https://miramedia.example.com"
              />
              <p className="text-xs text-muted-foreground">
                Public URL the frontend is served from. Used in notification links and OIDC
                redirects.
              </p>
            </div>
            <div className="space-y-2">
              <Label>
                CORS URLs (comma-separated)
                <OverrideMarker path={["misc", "cors_urls"]} />
              </Label>
              <Input
                aria-label="CORS URLs (comma-separated)"
                value={Array.isArray(m.cors_urls) ? (m.cors_urls as string[]).join(", ") : ""}
                onChange={(e) => setMiscPath(["cors_urls"], csvToArray(e.target.value))}
                placeholder="http://localhost:5555"
              />
              <p className="text-xs text-muted-foreground">
                Browser origins allowed to call the API. Add LAN/remote URLs you load the UI from.
              </p>
            </div>
            <div className="space-y-2">
              <Label>
                Timezone
                <OverrideMarker path={["misc", "timezone"]} />
              </Label>
              <TimezoneCombobox
                value={String(m.timezone ?? "")}
                onChange={(v) => setMiscPath(["timezone"], v)}
              />
              <p className="text-xs text-muted-foreground">
                Timezone used for air dates and for the encode window. Empty uses the zone of the
                server.
              </p>
            </div>
            <NumberField
              label="Log Retention (days)"
              path={["misc", "log_retention_days"]}
              section={misc}
              set={setMiscPath}
              min={0}
              hint="Activity log entries older than this are auto-deleted daily. 0 keeps all logs."
            />
          </div>
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label>
                Development mode
                <OverrideMarker path={["misc", "development"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Verbose logging and dev-only conveniences. Leave off in production.
              </p>
            </div>
            <Switch
              aria-label="Development mode"
              checked={Boolean(m.development)}
              onCheckedChange={(v) => setMiscPath(["development"], v)}
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Storage Paths</CardTitle>
          <CardDescription>
            Directories used for images and torrent storage. Edit movie and show roots on Libraries.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid gap-4 md:grid-cols-2">
            {STORAGE_PATHS.map(([k, label]) => (
              <div key={k} className="space-y-2">
                <Label>
                  {label}
                  <OverrideMarker path={["misc", k]} />
                </Label>
                <Input
                  aria-label={label}
                  value={String(m[k] ?? "")}
                  onChange={(e) => setMiscPath([k], e.target.value)}
                />
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex min-w-0 items-start justify-between gap-4">
            <div className="min-w-0 space-y-1.5">
              <CardTitle>
                Cloudflare Bypass
                <OverrideMarker path={["cloudflare", "enabled"]} />
              </CardTitle>
              <CardDescription>
                Shared by indexers, subtitle providers, and any future module. When enabled, it
                auto-activates whenever a request hits a Cloudflare challenge response. Pick a{" "}
                <strong>solver backend</strong> below to earn <code>cf_clearance</code> cookies;
                they&apos;re replayed via curl_cffi with a matching browser TLS fingerprint. When
                off, it is never invoked — no chromium, no resources consumed — and protected sites
                fail to fetch.
              </CardDescription>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <OverrideMarker path={["cloudflare", "enabled"]} />
              <Switch
                aria-label="Cloudflare Bypass"
                checked={cf.enabled !== false}
                onCheckedChange={(v) => setCloudflarePath(["enabled"], v)}
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* Backend provider selector */}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <Label>
                Backend Provider
                <OverrideMarker path={["cloudflare", "solver"]} />
              </Label>
              <Select value={solver} onValueChange={(v) => setCloudflarePath(["solver"], v)}>
                <SelectTrigger aria-label="Backend Provider" className="w-full">
                  {/* Render the label from the same source as the items so the
                      selected text matches what's shown in the open dropdown. */}
                  {CF_SOLVERS.find(([v]) => v === solver)?.[1] ?? "Native"}
                </SelectTrigger>
                <SelectContent>
                  {CF_SOLVERS.map(([value, label]) => (
                    <SelectItem key={value} value={value}>
                      {label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                {CF_SOLVERS.find(([v]) => v === solver)?.[2]}
              </p>
            </div>
            <div className="space-y-2">
              <Label>
                Proxy
                <OverrideMarker path={["cloudflare", "proxy"]} />
              </Label>
              <Input
                aria-label="Proxy"
                value={secretInputDisplayValue(proxy)}
                onChange={(e) => setCloudflarePath(["proxy"], e.target.value)}
                placeholder={proxy === SECRET_MASK ? "unchanged" : "scheme://[user:pass@]host:port"}
              />
              <p className="text-xs text-muted-foreground">
                Optional residential/mobile proxy for curl_cffi replay + the byparr/flaresolverr
                sidecars&apos; own egress. Empty = direct.
              </p>
            </div>
          </div>

          {solver === "remote" && (
            <div className="space-y-2">
              <Label>
                Remote Browser Endpoint
                <OverrideMarker path={["cloudflare", "remote", "endpoint"]} />
              </Label>
              <Input
                aria-label="Remote Browser Endpoint"
                value={String(remote.endpoint ?? "")}
                onChange={(e) => setCloudflarePath(["remote", "endpoint"], e.target.value)}
                placeholder="http://host.docker.internal:9222"
              />
              <p className="text-xs text-muted-foreground">
                On a machine with a real GPU, run{" "}
                <code>chrome --remote-debugging-port=9222 --user-data-dir=/tmp/cf</code> (not
                headless, not <code>--disable-gpu</code>) and point here. From a container,{" "}
                <code>host.docker.internal</code> reaches the host; a LAN box is its IP.
              </p>
            </div>
          )}

          {solver === "byparr" && (
            <div className="space-y-2">
              <Label>
                Byparr URL
                <OverrideMarker path={["cloudflare", "byparr", "url"]} />
              </Label>
              <Input
                aria-label="Byparr URL"
                value={String(byparr.url ?? "")}
                onChange={(e) => setCloudflarePath(["byparr", "url"], e.target.value)}
                placeholder="http://byparr:8191"
              />
              <p className="text-xs text-muted-foreground">
                URL of the Byparr sidecar (a commented service ships in docker-compose.yaml). Run it
                on a real-GPU host for a real fingerprint.
              </p>
            </div>
          )}

          {solver === "flaresolverr" && (
            <div className="space-y-2">
              <Label>
                FlareSolverr URL
                <OverrideMarker path={["cloudflare", "flaresolverr", "url"]} />
              </Label>
              <Input
                aria-label="FlareSolverr URL"
                value={String(flaresolverr.url ?? "")}
                onChange={(e) => setCloudflarePath(["flaresolverr", "url"], e.target.value)}
                placeholder="http://flaresolverr:8191"
              />
              <p className="text-xs text-muted-foreground">URL of the FlareSolverr sidecar.</p>
            </div>
          )}

          {solver === "browser_run" && (
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label>
                  Cloudflare Account ID
                  <OverrideMarker path={["cloudflare", "browser_run", "account_id"]} />
                </Label>
                <Input
                  aria-label="Cloudflare Account ID"
                  value={String(browserRun.account_id ?? "")}
                  onChange={(e) => setCloudflarePath(["browser_run", "account_id"], e.target.value)}
                  placeholder="Cloudflare account id"
                />
              </div>
              <div className="space-y-2">
                <Label>
                  Cloudflare API Token
                  <OverrideMarker path={["cloudflare", "browser_run", "api_token"]} />
                </Label>
                <SecretInput
                  aria-label="Cloudflare API Token"
                  value={String(browserRun.api_token ?? "")}
                  onValueChange={(v) => setCloudflarePath(["browser_run", "api_token"], v)}
                  placeholder="token with Browser Rendering permission"
                />
              </div>
            </div>
          )}

          {solver === "firecrawl" && (
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label>
                  Firecrawl API URL
                  <OverrideMarker path={["cloudflare", "firecrawl", "base_url"]} />
                </Label>
                <Input
                  aria-label="Firecrawl API URL"
                  value={String(firecrawl.base_url ?? "")}
                  onChange={(e) => setCloudflarePath(["firecrawl", "base_url"], e.target.value)}
                  placeholder="https://api.firecrawl.dev"
                />
              </div>
              <div className="space-y-2">
                <Label>
                  Firecrawl API Key
                  <OverrideMarker path={["cloudflare", "firecrawl", "api_key"]} />
                </Label>
                <SecretInput
                  aria-label="Firecrawl API Key"
                  value={String(firecrawl.api_key ?? "")}
                  onValueChange={(v) => setCloudflarePath(["firecrawl", "api_key"], v)}
                  placeholder="fc-..."
                />
              </div>
            </div>
          )}

          <Separator />

          {solver === "native" && (
            <div className="space-y-2">
              <Label>
                Browser Path
                <OverrideMarker path={["cloudflare", "browser_path"]} />
              </Label>
              <Input
                aria-label="Browser Path"
                value={String(cf.browser_path ?? "")}
                onChange={(e) => setCloudflarePath(["browser_path"], e.target.value)}
                placeholder="Auto-detect"
              />
              <p className="text-xs text-muted-foreground">
                Path to a Chrome/Chromium binary. Leave empty for auto-detection. (Remote uses the
                browser on the remote host instead.)
              </p>
            </div>
          )}

          {!isExternal && (
            <div className="flex items-center justify-between rounded-md border px-4 py-3">
              <div className="space-y-0.5">
                <Label>
                  Warm up browser on startup
                  <OverrideMarker path={["cloudflare", "warmup_on_startup"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Pre-launch chromium at boot so the first search skips the 5–8s cold-start. Turn
                  off on memory-constrained hosts (idle chromium ≈ 150 MB).
                </p>
              </div>
              <Switch
                aria-label="Warm up browser on startup"
                checked={cf.warmup_on_startup !== false}
                onCheckedChange={(v) => setCloudflarePath(["warmup_on_startup"], v)}
              />
            </div>
          )}

          {/* Universal — the cookie cache + curl_cffi replay every backend feeds. */}
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Cookie TTL (seconds)"
              path={["cloudflare", "cookie_ttl_seconds"]}
              section={cloudflare}
              set={setCloudflarePath}
              min={60}
              hint="How long harvested CF sessions stay cached. Used by every backend that returns cookies."
            />
            <div className="space-y-2">
              <Label>
                Impersonation Profile
                <OverrideMarker path={["cloudflare", "impersonate_profile"]} />
              </Label>
              <Input
                aria-label="Impersonation Profile"
                value={String(cf.impersonate_profile ?? "")}
                onChange={(e) => setCloudflarePath(["impersonate_profile"], e.target.value)}
                placeholder="chrome131"
              />
              <p className="text-xs text-muted-foreground">
                curl_cffi browser fingerprint used for replay (chrome120, chrome131, safari17,
                firefox133, etc).
              </p>
            </div>
          </div>

          {!isExternal && (
            <div>
              <p className="mb-2 text-sm font-medium">Timeouts (seconds)</p>
              <p className="mb-3 text-xs text-muted-foreground">
                A protected request runs in order: <strong>start browser</strong> (cold start only —
                normally already warm) → <strong>load page</strong> → if challenged,{" "}
                <strong>wait for challenge JS</strong> → <strong>solve &amp; recheck</strong>. Each
                value caps its own phase; the overall request budget is their sum (shown below).
                Increase them on slow NAS hardware.
              </p>
              <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
                <NumberField
                  label="Browser Launch"
                  path={["cloudflare", "browser_launch_timeout_seconds"]}
                  section={cloudflare}
                  set={setCloudflarePath}
                  min={1}
                  hint="Wait for chromium to start up (warmup + first launch)."
                />
                <NumberField
                  label="Page Load"
                  path={["cloudflare", "page_load_timeout_seconds"]}
                  section={cloudflare}
                  set={setCloudflarePath}
                  min={1}
                  hint="Single page navigation (challenge page + direct fetch)."
                />
                <NumberField
                  label="Challenge Wait"
                  path={["cloudflare", "challenge_wait_seconds"]}
                  section={cloudflare}
                  set={setCloudflarePath}
                  min={0}
                  step={0.5}
                  hint="Time for Cloudflare challenge JS (Turnstile) to render before solving."
                />
                <NumberField
                  label="Solve"
                  path={["cloudflare", "solve_timeout_seconds"]}
                  section={cloudflare}
                  set={setCloudflarePath}
                  min={1}
                  hint="How long to keep attempting to solve + check for the cf_clearance cookie."
                />
              </div>

              <div className="mt-4 rounded-md border bg-muted/40 px-4 py-3">
                <p className="text-xs font-medium text-muted-foreground">Total request budget</p>
                <p className="mt-1 font-mono text-sm">
                  <span title="Browser launch">{cfLaunch}</span>
                  <span className="text-muted-foreground"> + </span>
                  <span title="Page load">{cfPageLoad}</span>
                  <span className="text-muted-foreground"> + </span>
                  <span title="Challenge wait">{cfChallenge}</span>
                  <span className="text-muted-foreground"> + </span>
                  <span title="Solve">{cfSolve}</span>
                  <span className="text-muted-foreground"> = </span>
                  <span className="font-semibold">{cfTotal}s</span>
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  launch + load + challenge + solve — the maximum a single protected request can
                  take before giving up.
                </p>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
