"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { setMovieQualityUpgrades } from "@/lib/api/gen/endpoints/movies/movies";
import { setShowQualityUpgrades } from "@/lib/api/gen/endpoints/shows/shows";
import type { PublicMovie } from "@/lib/api/gen/models";

type UpgradeRule = { quality_upgrades: boolean | null; upgrade_until_quality: string | null };

/** The quality upgrade rule of one title. The empty values use the global settings. */
export function QualityUpgradesFields({
  media,
  mediaType,
  qualityNames,
}: {
  media: Pick<PublicMovie, "id" | "quality_upgrades" | "upgrade_until_quality">;
  mediaType: "movie" | "show";
  qualityNames: string[];
}) {
  const queryClient = useQueryClient();
  const stored: UpgradeRule = {
    quality_upgrades: media.quality_upgrades ?? null,
    upgrade_until_quality: media.upgrade_until_quality ?? null,
  };
  const save = useMutation({
    mutationFn: async (rule: UpgradeRule): Promise<void> => {
      if (mediaType === "movie") await setMovieQualityUpgrades(media.id!, rule);
      else await setShowQualityUpgrades(media.id!, rule);
    },
    onSuccess: () => {
      toast.success("Quality upgrade rule updated");
      return queryClient.invalidateQueries({ queryKey: [mediaType, media.id] });
    },
    onError: (error) => toast.error(apiErrorDetail(error, "Failed to update quality upgrades")),
  });
  const rule = save.isPending ? save.variables : stored;

  return (
    <>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${mediaType}-quality-upgrades`}>Quality Upgrades</Label>
        <Select
          value={rule.quality_upgrades == null ? "null" : String(rule.quality_upgrades)}
          disabled={save.isPending}
          onValueChange={(v) =>
            save.mutate({ ...stored, quality_upgrades: v === "null" ? null : v === "true" })
          }
        >
          <SelectTrigger id={`${mediaType}-quality-upgrades`} className="w-full">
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
          Download a better {mediaType === "movie" ? "file" : "file of an episode"} after the first
          one. Needs continuous download.
        </p>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${mediaType}-upgrade-until`}>Upgrade Until</Label>
        <Select
          value={rule.upgrade_until_quality ?? ""}
          disabled={save.isPending || rule.quality_upgrades === false}
          onValueChange={(v) => save.mutate({ ...stored, upgrade_until_quality: v || null })}
        >
          <SelectTrigger id={`${mediaType}-upgrade-until`} className="w-full">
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
