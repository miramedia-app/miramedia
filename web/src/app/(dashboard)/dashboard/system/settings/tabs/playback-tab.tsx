"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

export function PlaybackTab({
  streams,
  setStreamsPath,
  playback,
  setPlaybackPath,
}: {
  streams: AnyObj;
  setStreamsPath: SetPath;
  playback: AnyObj;
  setPlaybackPath: SetPath;
}) {
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Playback Settings</CardTitle>
          <CardDescription>
            In-browser playback, the HLS transcode cache, and resume rows.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Streaming
                  <OverrideMarker path={["streams", "enabled"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Allow playing media in the browser. When off, play buttons are hidden and stream
                  endpoints are disabled.
                </p>
              </div>
              <Switch
                aria-label="Streaming"
                checked={Boolean(streams.enabled ?? true)}
                onCheckedChange={(v) => setStreamsPath(["enabled"], v)}
              />
            </div>
            <div
              className={`flex items-center justify-between gap-4 border-t pt-3 ${
                (streams.enabled ?? true) ? "" : "opacity-50"
              }`}
            >
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Continue Watching
                  <OverrideMarker path={["playback", "continue_watching"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  In-progress movies and episodes on the dashboard. Disabling hides the row.
                </p>
              </div>
              <Switch
                aria-label="Continue Watching"
                checked={Boolean(playback.continue_watching ?? true)}
                onCheckedChange={(v) => setPlaybackPath(["continue_watching"], v)}
                disabled={!(streams.enabled ?? true)}
              />
            </div>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="HLS cache max size (GB)"
              path={["streams", "hls_cache_max_gb"]}
              section={streams}
              set={setStreamsPath}
              min={0}
              step="any"
            />
            <NumberField
              label="HLS cache max age (days)"
              path={["streams", "hls_cache_max_age_days"]}
              section={streams}
              set={setStreamsPath}
              min={0}
            />
            <NumberField
              label="Videos converted at the same time"
              path={["streams", "max_transcodes"]}
              section={streams}
              set={setStreamsPath}
              min={0}
              step={1}
              hint="For files that the browser cannot play. 0 means no limit."
            />
          </div>
          <div className="flex items-center justify-between gap-4 rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">
                Downloads
                <OverrideMarker path={["streams", "downloads"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                Allow downloading media files from the player. Disabling hides the Download buttons
                and blocks download requests. Independent of Streaming.
              </p>
            </div>
            <Switch
              aria-label="Downloads"
              checked={Boolean(streams.downloads ?? true)}
              onCheckedChange={(v) => setStreamsPath(["downloads"], v)}
            />
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
