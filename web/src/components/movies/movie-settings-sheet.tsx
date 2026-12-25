"use client";

import * as React from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Settings, RefreshCw } from "lucide-react";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { LanguageMultiCombobox } from "@/components/ui/language-multi-combobox";
import { LibraryCombobox } from "@/components/library-combobox";
import { MoveLibraryButton } from "@/components/move-library-button";
import { PreferenceMultiSelect } from "@/components/preference-multi-select";
import { useUser } from "@/components/providers/user-provider";
import { useMediaPreferences } from "@/hooks/use-media-preferences";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { setMovieQualityUpgrades } from "@/lib/api/gen/endpoints/movies/movies";
import type { PublicMovie } from "@/lib/api/gen/models";

type Movie = PublicMovie;

export function MovieSettingsSheet({ movie }: { movie: Movie }) {
  const [open, setOpen] = React.useState(false);

  return (
    <Sheet open={open} onOpenChange={setOpen}>
      <SheetTrigger render={<Button variant="outline" size="sm" />}>
        <Settings className="h-4 w-4" />
        Settings
      </SheetTrigger>
      <SheetContent side="right" className="w-[88vw] overflow-y-auto sm:w-80 sm:max-w-sm">
        {open ? <MovieSettingsBody movie={movie} /> : null}
      </SheetContent>
    </Sheet>
  );
}

function MovieSettingsBody({ movie }: { movie: Movie }) {
  const prefs = useMediaPreferences(movie, "movie");
  const { user } = useUser();

  return (
    <>
      <SheetHeader>
        <SheetTitle>Movie Settings</SheetTitle>
        <SheetDescription>{movie.name}</SheetDescription>
      </SheetHeader>

      <div className="flex flex-col gap-6 px-4 py-6">
        {prefs.loadError ? (
          <p className="text-sm text-muted-foreground">{prefs.loadError}</p>
        ) : (
          <>
            <PreferenceMultiSelect
              label="Preferred Quality"
              mode={prefs.qualityMode}
              selected={prefs.qualitySelected}
              options={prefs.enabledQualityNames}
              onChange={prefs.saveQuality}
              description="Use global default, accept Any, or restrict to specific qualities."
            />

            <PreferenceMultiSelect
              label="Preferred Codec"
              mode={prefs.codecMode}
              selected={prefs.codecSelected}
              options={prefs.enabledCodecNames}
              onChange={prefs.saveCodec}
              description="Use global default, accept Any, or restrict to specific codecs."
            />
          </>
        )}

        <div className="flex flex-col gap-2">
          <Label>Subtitle Languages</Label>
          <LanguageMultiCombobox
            forSubtitles
            value={prefs.subtitleLanguages}
            onChange={prefs.saveSubtitleLanguages}
            placeholder="Add a language"
          />
          <p className="text-xs text-muted-foreground">Leave empty to use global default.</p>
        </div>

        <div className="flex flex-col gap-2">
          <Label>Continuous Download</Label>
          <Select
            value={movie.continuous_download == null ? "null" : String(movie.continuous_download)}
            onValueChange={prefs.saveContinuousDownload}
          >
            <SelectTrigger className="w-full">
              <SelectValue>
                {(v) => (v === "true" ? "On" : v === "false" ? "Off" : "Use global default")}
              </SelectValue>
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="null">Use global default</SelectItem>
              <SelectItem value="true">On</SelectItem>
              <SelectItem value="false">Off</SelectItem>
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">Auto-download this movie when available.</p>
        </div>

        {prefs.loadError ? null : (
          <MovieQualityUpgrades movie={movie} qualityNames={prefs.enabledQualityNames} />
        )}

        <Separator />

        <div className="flex items-center justify-between gap-3">
          <div>
            <Label>Skip this movie</Label>
            <p className="text-xs text-muted-foreground">Prevent automatic downloads.</p>
          </div>
          <Switch checked={!!movie.skipped} onCheckedChange={prefs.toggleSkipped} />
        </div>

        {user?.is_superuser && (
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-3">
              <div>
                <Label htmlFor="movie-keep-forever">Keep forever</Label>
                <p className="text-xs text-muted-foreground">
                  Library prune will never delete this title’s files.
                </p>
              </div>
              <Switch
                id="movie-keep-forever"
                className="coarse:after:-inset-y-3.5"
                checked={!!movie.prune_exempt}
                disabled={prefs.savingPruneExempt}
                onCheckedChange={prefs.setPruneExempt}
              />
            </div>
            {prefs.pruneExemptError && (
              <p role="alert" className="text-sm text-destructive">
                {prefs.pruneExemptError}
              </p>
            )}
          </div>
        )}

        <Separator />

        <div className="flex flex-col gap-2">
          <Label>Library</Label>
          <div className="flex items-center gap-2">
            <LibraryCombobox media={movie} mediaType="movie" />
            <MoveLibraryButton
              mediaId={movie.id!}
              mediaType="movie"
              currentLibrary={movie.library || "Default"}
            />
          </div>
        </div>

        <Separator />

        <div className="flex flex-col gap-2">
          <Label>Refresh Metadata</Label>
          <p className="text-xs text-muted-foreground">
            Re-fetch title, overview, rating, and poster from the metadata provider.
          </p>
          <Button
            variant="outline"
            size="sm"
            disabled={prefs.refreshing}
            onClick={prefs.refreshMetadata}
          >
            <RefreshCw className={`h-4 w-4 ${prefs.refreshing ? "animate-spin" : ""}`} />
            {prefs.refreshing ? "Refreshing…" : "Refresh Metadata"}
          </Button>
        </div>
      </div>
    </>
  );
}

type UpgradeRule = { quality_upgrades: boolean | null; upgrade_until_quality: string | null };

function MovieQualityUpgrades({ movie, qualityNames }: { movie: Movie; qualityNames: string[] }) {
  const queryClient = useQueryClient();
  const stored: UpgradeRule = {
    quality_upgrades: movie.quality_upgrades ?? null,
    upgrade_until_quality: movie.upgrade_until_quality ?? null,
  };
  const save = useMutation({
    mutationFn: (rule: UpgradeRule) => setMovieQualityUpgrades(movie.id!, rule),
    onSuccess: () => {
      toast.success("Quality upgrade rule updated");
      return queryClient.invalidateQueries({ queryKey: ["movie", movie.id] });
    },
    onError: (error) => toast.error(apiErrorDetail(error, "Failed to update quality upgrades")),
  });
  const rule = save.isPending ? save.variables : stored;

  return (
    <>
      <div className="flex flex-col gap-2">
        <Label htmlFor="movie-quality-upgrades">Quality Upgrades</Label>
        <Select
          value={rule.quality_upgrades == null ? "null" : String(rule.quality_upgrades)}
          disabled={save.isPending}
          onValueChange={(v) =>
            save.mutate({ ...stored, quality_upgrades: v === "null" ? null : v === "true" })
          }
        >
          <SelectTrigger id="movie-quality-upgrades" className="w-full">
            <SelectValue>
              {(v) => (v === "true" ? "On" : v === "false" ? "Off" : "Use global default")}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="null">Use global default</SelectItem>
            <SelectItem value="true">On</SelectItem>
            <SelectItem value="false">Off</SelectItem>
          </SelectContent>
        </Select>
        <p className="text-xs text-muted-foreground">
          Download a better resolution after the first file. Needs continuous download.
        </p>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor="movie-upgrade-until">Upgrade Until</Label>
        <Select
          value={rule.upgrade_until_quality ?? ""}
          disabled={save.isPending || rule.quality_upgrades === false}
          onValueChange={(v) => save.mutate({ ...stored, upgrade_until_quality: v || null })}
        >
          <SelectTrigger id="movie-upgrade-until" className="w-full">
            <SelectValue>{(v) => v || "Use global default"}</SelectValue>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="">Use global default</SelectItem>
            {qualityNames.map((name) => (
              <SelectItem key={name} value={name}>
                {name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </>
  );
}
