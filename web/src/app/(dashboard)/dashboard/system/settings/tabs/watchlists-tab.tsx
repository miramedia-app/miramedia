"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import type { AnyObj, SetPath } from "../_shared";

export function WatchlistsTab({
  watchlists,
  setWatchlistsPath,
}: {
  watchlists: AnyObj;
  setWatchlistsPath: SetPath;
}) {
  const wl = watchlists;
  const native = (wl.native as AnyObj | undefined) ?? {};

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Watchlist Settings</CardTitle>
          <CardDescription>
            Shared options for custom lists, Watch Next, and Upcoming. Watchlists are active
            whenever Native Watchlists below is enabled.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">
                Auto-remove watched items
                <OverrideMarker path={["watchlists", "auto_remove_watched"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                When a movie or episode is marked watched (or finishes playback), remove matching
                items from custom lists. Marking a whole show watched also removes show entries.
              </p>
            </div>
            <Switch
              aria-label="Auto-remove watched items"
              checked={Boolean(wl.auto_remove_watched)}
              onCheckedChange={(v) => setWatchlistsPath(["auto_remove_watched"], v)}
            />
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <NumberField
              label="Max lists per user"
              path={["watchlists", "max_lists_per_user"]}
              section={watchlists}
              set={setWatchlistsPath}
              min={0}
              max={500}
              hint="0 = no extra limit. The maximum is 500."
            />
            <NumberField
              label="Max items per list"
              path={["watchlists", "max_items_per_list"]}
              section={watchlists}
              set={setWatchlistsPath}
              min={0}
              max={10000}
              hint="0 = no extra limit. The maximum is 10,000."
            />
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-4">
            <div>
              <CardTitle>
                Native Watchlists
                <OverrideMarker path={["watchlists", "native", "enabled"]} />
              </CardTitle>
              <CardDescription>
                Built-in custom lists, Watch Next, and Upcoming. No external service required.
                Disabling hides the Watchlists sidebar link.
              </CardDescription>
            </div>
            <Switch
              aria-label="Native Watchlists"
              checked={Boolean(native.enabled ?? true)}
              onCheckedChange={(v) => setWatchlistsPath(["native", "enabled"], v)}
            />
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          <div className="flex items-center justify-between gap-4 rounded-md border px-4 py-3">
            <div className="space-y-0.5">
              <Label className="text-sm font-medium">
                Custom lists
                <OverrideMarker path={["watchlists", "native", "custom_lists"]} />
              </Label>
              <p className="text-xs text-muted-foreground">
                User-created private lists on the Watchlists hub. Disabling hides Create list and
                Add to Watchlist.
              </p>
            </div>
            <Switch
              aria-label="Custom lists"
              checked={Boolean(native.custom_lists ?? true)}
              onCheckedChange={(v) => setWatchlistsPath(["native", "custom_lists"], v)}
            />
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Watch Next
                  <OverrideMarker path={["watchlists", "native", "watch_next"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Next downloaded episode for each started show. Shown as a pinned hub card.
                </p>
              </div>
              <Switch
                aria-label="Watch Next"
                checked={Boolean(native.watch_next ?? true)}
                onCheckedChange={(v) => setWatchlistsPath(["native", "watch_next"], v)}
              />
            </div>
            <div
              className={`flex items-center justify-between gap-4 border-t pt-3 ${
                (native.watch_next ?? true) ? "" : "opacity-50"
              }`}
            >
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Include Specials
                  <OverrideMarker path={["watchlists", "native", "watch_next_include_specials"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  When on, Watch Next includes season 0 / specials unless a request overrides it.
                </p>
              </div>
              <Switch
                aria-label="Include Specials"
                checked={Boolean(native.watch_next_include_specials)}
                onCheckedChange={(v) =>
                  setWatchlistsPath(["native", "watch_next_include_specials"], v)
                }
                disabled={!(native.watch_next ?? true)}
              />
            </div>
            <div
              className={`flex items-center justify-between gap-4 border-t pt-3 ${
                (native.watch_next ?? true) ? "" : "opacity-50"
              }`}
            >
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Include Shows Not Started
                  <OverrideMarker path={["watchlists", "native", "watch_next_include_unstarted"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  When on, Watch Next also shows the first episode of each show that a user never
                  started. The newest imports are first, after the started shows.
                </p>
              </div>
              <Switch
                aria-label="Include shows not started"
                checked={Boolean(native.watch_next_include_unstarted)}
                onCheckedChange={(v) =>
                  setWatchlistsPath(["native", "watch_next_include_unstarted"], v)
                }
                disabled={!(native.watch_next ?? true)}
              />
            </div>
          </div>

          <div className="space-y-3 rounded-md border px-4 py-3">
            <div className="flex items-center justify-between gap-4">
              <div className="space-y-0.5">
                <Label className="text-sm font-medium">
                  Upcoming
                  <OverrideMarker path={["watchlists", "native", "upcoming"]} />
                </Label>
                <p className="text-xs text-muted-foreground">
                  Release schedule for tracked library items. Shown as a pinned hub card.
                </p>
              </div>
              <Switch
                aria-label="Upcoming"
                checked={Boolean(native.upcoming ?? true)}
                onCheckedChange={(v) => setWatchlistsPath(["native", "upcoming"], v)}
              />
            </div>
            <div className="grid gap-4 border-t pt-3 md:grid-cols-2">
              <NumberField
                label="Default past days"
                path={["watchlists", "native", "upcoming_default_past_days"]}
                section={watchlists}
                set={setWatchlistsPath}
                min={0}
                max={183}
              />
              <NumberField
                label="Default future days"
                path={["watchlists", "native", "upcoming_default_future_days"]}
                section={watchlists}
                set={setWatchlistsPath}
                min={0}
                max={183}
              />
            </div>
            <p className="text-xs text-muted-foreground">
              Initial Upcoming date window when no range is chosen (e.g. today → +30). At most 183
              days on each side.
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
