"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { SecretInput } from "@/components/ui/secret-input";
import { TestButton } from "@/components/ui/test-button";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import { csvToArray, type AnyObj, type SetPath } from "../_shared";

export function MetadataTab({
  metadata,
  setMetadataPath,
}: {
  metadata: AnyObj;
  setMetadataPath: SetPath;
}) {
  const meta = metadata;
  const native = (meta.native as AnyObj | undefined) ?? {};
  const tvmaze = (native.tvmaze as AnyObj | undefined) ?? {};
  const cinemeta = (native.cinemeta as AnyObj | undefined) ?? {};
  const tmdb = (meta.tmdb as AnyObj | undefined) ?? {};
  const tvdb = (meta.tvdb as AnyObj | undefined) ?? {};
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Metadata Settings</CardTitle>
          <CardDescription>
            How often MiraMedia reads the metadata of each title again.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Refresh Interval (hours)"
              path={["metadata", "check_interval_hours"]}
              section={metadata}
              set={setMetadataPath}
              min={1}
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Native Metadata</CardTitle>
          <CardDescription>Providers used to fetch show and movie metadata.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">
                TVmaze
                <OverrideMarker path={["metadata", "native", "tvmaze", "enabled"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Free source for shows that Cinemeta does not have. No API key required.
              </p>
            </div>
            <Switch
              aria-label="TVmaze"
              checked={Boolean(tvmaze.enabled ?? true)}
              onCheckedChange={(v) => setMetadataPath(["native", "tvmaze", "enabled"], v)}
            />
          </div>

          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">
                Cinemeta
                <OverrideMarker path={["metadata", "native", "cinemeta", "enabled"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Free source for movies, shows, and trending lists. No API key required.
              </p>
            </div>
            <Switch
              aria-label="Cinemeta"
              checked={Boolean(cinemeta.enabled ?? true)}
              onCheckedChange={(v) => setMetadataPath(["native", "cinemeta", "enabled"], v)}
            />
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  TMDB
                  <OverrideMarker path={["metadata", "tmdb", "enabled"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  The Movie Database. Requires a free API key from{" "}
                  <a
                    href="https://www.themoviedb.org/settings/api"
                    target="_blank"
                    className="underline"
                    rel="noreferrer"
                  >
                    themoviedb.org
                  </a>
                  .
                </p>
              </div>
              <div className="flex items-center gap-2">
                <TestButton integration="tmdb" getConfig={() => tmdb} />
                <Switch
                  aria-label="TMDB"
                  checked={Boolean(tmdb.enabled)}
                  onCheckedChange={(v) => setMetadataPath(["tmdb", "enabled"], v)}
                />
              </div>
            </div>
            <div className="space-y-2">
              <Label htmlFor="tmdb-api-key">
                API Key
                <OverrideMarker path={["metadata", "tmdb", "api_key"]} />
              </Label>
              <SecretInput
                id="tmdb-api-key"
                value={String(tmdb.api_key ?? "")}
                onValueChange={(v) => setMetadataPath(["tmdb", "api_key"], v)}
                placeholder="Enter your TMDB API key"
              />
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-2">
                <Label>
                  Default Language
                  <OverrideMarker path={["metadata", "tmdb", "default_language"]} />
                </Label>
                <Input
                  aria-label="Default Language"
                  value={String(tmdb.default_language ?? "")}
                  onChange={(e) => setMetadataPath(["tmdb", "default_language"], e.target.value)}
                  placeholder="en"
                />
              </div>
              <div className="space-y-2">
                <Label>
                  Primary Languages (comma-separated)
                  <OverrideMarker path={["metadata", "tmdb", "primary_languages"]} />
                </Label>
                <Input
                  aria-label="Primary Languages (comma-separated)"
                  value={
                    Array.isArray(tmdb.primary_languages)
                      ? (tmdb.primary_languages as string[]).join(", ")
                      : ""
                  }
                  onChange={(e) =>
                    setMetadataPath(["tmdb", "primary_languages"], csvToArray(e.target.value))
                  }
                  placeholder="e.g. no, sv"
                />
              </div>
            </div>
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  TVDB
                  <OverrideMarker path={["metadata", "tvdb", "enabled"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  TheTVDB. Requires an API key from{" "}
                  <a
                    href="https://thetvdb.com/api-information"
                    target="_blank"
                    className="underline"
                    rel="noreferrer"
                  >
                    thetvdb.com
                  </a>
                  .
                </p>
              </div>
              <div className="flex items-center gap-2">
                <TestButton integration="tvdb" getConfig={() => tvdb} />
                <Switch
                  aria-label="TVDB"
                  checked={Boolean(tvdb.enabled)}
                  onCheckedChange={(v) => setMetadataPath(["tvdb", "enabled"], v)}
                />
              </div>
            </div>
            <div className="space-y-2">
              <Label htmlFor="tvdb-api-key">
                API Key
                <OverrideMarker path={["metadata", "tvdb", "api_key"]} />
              </Label>
              <SecretInput
                id="tvdb-api-key"
                value={String(tvdb.api_key ?? "")}
                onValueChange={(v) => setMetadataPath(["tvdb", "api_key"], v)}
                placeholder="Enter your TVDB API key"
              />
            </div>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
