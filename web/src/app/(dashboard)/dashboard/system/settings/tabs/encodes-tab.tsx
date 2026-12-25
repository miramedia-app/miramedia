"use client";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { EncodePreviewCompare } from "@/components/encode/encode-preview-compare";
import { EncodePreviewPanel } from "@/components/encode/encode-preview-panel";
import type { EncodeSettingsSchema } from "@/lib/api/gen/models";
import type { AnyObj, SetPath } from "../_shared";
import { OverrideMarker } from "../_marker";
import { PolicyField, PolicySwitchRow } from "./policy-fields";
type Encode = EncodeSettingsSchema;
const PRESETS = [
  "ultrafast",
  "superfast",
  "veryfast",
  "faster",
  "fast",
  "medium",
  "slow",
  "slower",
  "veryslow",
] as const;
export function EncodesTab({ encode, setEncodePath }: { encode: AnyObj; setEncodePath: SetPath }) {
  const e = encode as Encode;
  const field = (
    key: keyof Encode,
    label: string,
    fallback: string | number | boolean,
    options?: readonly string[],
    min?: number,
    max?: number,
  ) => (
    <PolicyField
      key={key}
      path={["encode", key]}
      label={label}
      value={(e[key] ?? fallback) as string | number | boolean}
      setPath={setEncodePath}
      options={options}
      min={min}
      max={max}
    />
  );
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Encode Settings</CardTitle>
          <CardDescription>
            Target profile, schedule, and load for library encodes. Encodes are active when Native
            Encodes is enabled. Matching files are left unchanged.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            {field("target_video_codec", "Video codec", "h264", ["h264", "h265"])}
            {field("target_audio_codec", "Audio codec", "aac", ["aac", "copy"])}
            {field("target_container", "Container", "mp4", ["mp4", "mkv", "keep"])}
            {field("max_height", "Maximum height", 0, ["0", "480", "720", "1080", "2160"])}
          </div>
          <p className="text-xs text-muted-foreground">
            Embedded subtitle tracks are not kept; sidecar subtitles are kept.
          </p>
          <PolicySwitchRow
            path={["encode", "reencode_hdr"]}
            label="Re-encode HDR files"
            description="Include HDR sources in the queue. When off, HDR files are left unchanged."
            checked={e.reencode_hdr ?? false}
            setPath={setEncodePath}
          />
          <PolicySwitchRow
            path={["encode", "replace_only_if_smaller"]}
            label="Replace only if smaller"
            description="Keep the original file when the encoded output is not smaller."
            checked={e.replace_only_if_smaller ?? false}
            setPath={setEncodePath}
          />
          <div className="grid gap-4 md:grid-cols-2">
            {field("max_concurrent", "Maximum concurrent jobs", 1, undefined, 1, 8)}
            {field("scan_interval_hours", "Scan interval (hours)", 24, undefined, 1)}
            {field("window_start", "Window start", "")}
            {field("window_end", "Window end", "")}
          </div>
          <p className="text-xs text-muted-foreground">
            Use HH:MM for both window fields, or leave both empty to run at any time. The times use
            the Timezone setting on the General tab. Overnight windows are supported. A window
            ending does not stop running jobs.
          </p>
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-4">
            <CardTitle>
              Native Encodes
              <OverrideMarker path={["encode", "native", "enabled"]} />
            </CardTitle>
            <Switch
              aria-label="Enable Native Encodes"
              checked={e.native?.enabled ?? false}
              onCheckedChange={(v) => setEncodePath(["native", "enabled"], v)}
            />
          </div>
          <CardDescription>
            Off by default. When enabled, files that do not match the profile are queued and
            replaced after verification. The original library file is removed; torrent hardlinks
            keep their original bytes. ffmpeg must be on PATH (included in Docker).
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <PolicyField
            path={["encode", "native", "crf"]}
            label="CRF (lower is higher quality and larger)"
            value={e.native?.crf ?? 20}
            setPath={setEncodePath}
            min={0}
            max={51}
          />
          <PolicyField
            path={["encode", "native", "preset"]}
            label="Preset"
            value={e.native?.preset ?? "medium"}
            setPath={setEncodePath}
            options={PRESETS}
          />
        </CardContent>
      </Card>
      <EncodePreviewPanel />
      <EncodePreviewCompare />
    </div>
  );
}
