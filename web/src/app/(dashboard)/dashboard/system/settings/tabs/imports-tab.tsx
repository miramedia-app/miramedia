"use client";

import { confirmAction } from "@/components/confirm-dialog";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { clearScanCache } from "@/lib/api/gen/endpoints/imports/imports";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

export function ImportsTab({
  imports,
  setImportsPath,
  misc,
  setMiscPath,
}: {
  imports: AnyObj;
  setImportsPath: SetPath;
  misc: AnyObj;
  setMiscPath: SetPath;
}) {
  const imp = imports;
  const qc = useQueryClient();
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Import Settings</CardTitle>
          <CardDescription>
            How the library scanner matches and imports directories found in your library roots.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5 pr-4">
                <Label className="text-sm font-medium">
                  Automatic Library Scan
                  <OverrideMarker path={["imports", "auto_scan_enabled"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Periodically scan your library roots in the background and feed new directories
                  into the Imports page. This does not change the Movies or Shows pages — detected
                  items only appear under Imports.
                </p>
              </div>
              <Switch
                aria-label="Automatic Library Scan"
                checked={Boolean(imp.auto_scan_enabled)}
                onCheckedChange={(v) => setImportsPath(["auto_scan_enabled"], v)}
              />
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <NumberField
                label="Scan interval (hours)"
                path={["imports", "auto_scan_interval_hours"]}
                section={imports}
                set={setImportsPath}
                min={1}
                hint="Changing this reschedules the background scan without a restart."
              />
            </div>
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5 pr-4">
                <Label className="text-sm font-medium">
                  Automatic Import on Scan
                  <OverrideMarker path={["imports", "auto_import_on_scan"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  When enabled, the library scan creates (if needed) and imports the single
                  highest-confidence match — existing library item or provider hit — without human
                  review, as long as it clears the confidence threshold below.
                </p>
              </div>
              <Switch
                aria-label="Automatic Import on Scan"
                checked={Boolean(imp.auto_import_on_scan)}
                onCheckedChange={(v) => setImportsPath(["auto_import_on_scan"], v)}
              />
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <NumberField
                label="Minimum confidence to auto-import (0–1)"
                path={["imports", "auto_import_min_confidence"]}
                section={imports}
                set={setImportsPath}
                min={0}
                max={1}
                step={0.05}
                hint="Lower values import more aggressively but risk wrong matches. 0.9 is conservative; 1.0 requires an exact title + year match."
              />
            </div>
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between">
              <div className="space-y-0.5 pr-4">
                <Label className="text-sm font-medium">
                  Provider Matching
                  <OverrideMarker path={["imports", "provider_search_on_scan"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  When a scanned directory has no strong match against a tracked show/movie, query
                  the metadata provider by the detected name and year and surface the hits as
                  pickable candidates.
                </p>
              </div>
              <Switch
                aria-label="Provider Matching"
                checked={Boolean(imp.provider_search_on_scan ?? true)}
                onCheckedChange={(v) => setImportsPath(["provider_search_on_scan"], v)}
              />
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <NumberField
                label="Max provider results per directory"
                path={["imports", "provider_search_max_results"]}
                section={imports}
                set={setImportsPath}
                min={0}
              />
              <NumberField
                label="Auto-pick threshold (0–1)"
                path={["misc", "auto_pick_confidence_threshold"]}
                section={misc}
                set={setMiscPath}
                min={0}
                max={1}
                step={0.05}
                hint="When a scanned directory's top existing-library match meets this confidence, provider search is skipped."
              />
            </div>
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">Scan Cache</Label>
              <p className="text-xs text-muted-foreground">
                Persisted output of the most recent library scans. Clear it to drop stale
                <span className="font-mono"> imported </span>/
                <span className="font-mono"> failed </span>
                rows left behind by prior runs and force the next scan to re-evaluate every
                directory from scratch.
              </p>
            </div>
            <Button
              variant="outline"
              onClick={async () => {
                const confirmed = await confirmAction({
                  title: "Clear the library scan cache?",
                  description:
                    "This drops the cached scan results, except folders whose import waits or runs. The next Scan now will rebuild the list.",
                  confirmLabel: "Clear scan cache",
                });
                if (!confirmed) return;
                try {
                  await clearScanCache();
                  toast.success("Scan cache cleared");
                  await qc.invalidateQueries({ queryKey: ["imports"] });
                } catch {
                  toast.error("Failed to clear scan cache");
                }
              }}
            >
              Clear scan cache
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
