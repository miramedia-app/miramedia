/** Must match `REQUEST_SEASONS_MAX` and `SeasonNumber` in `miramedia/requests/schemas.py`. */
const SEASONS_MAX = 200;
const SEASON_NUMBER_MAX = 9999;

export const REQUEST_QUALITIES = [
  { value: "default", label: "Default" },
  { value: "1", label: "4K" },
  { value: "2", label: "1080p" },
  { value: "3", label: "720p" },
  { value: "4", label: "SD" },
] as const;

export function requestQualityLabel(quality: number | null | undefined): string {
  if (quality == null) return "Default";
  return REQUEST_QUALITIES.find((option) => option.value === String(quality))?.label ?? "Unknown";
}

/** Read "1, 3-5" as `[1, 3, 4, 5]`. Null when the text is not a list of seasons. */
export function parseSeasons(text: string): number[] | null {
  const seasons = new Set<number>();
  for (const part of text.split(",")) {
    if (!part.trim()) continue;
    const match = /^\s*(\d{1,4})\s*(?:-\s*(\d{1,4})\s*)?$/.exec(part);
    if (!match) return null;
    const first = Number(match[1]);
    const last = match[2] === undefined ? first : Number(match[2]);
    if (last < first || last > SEASON_NUMBER_MAX) return null;
    for (let season = first; season <= last; season++) {
      seasons.add(season);
      if (seasons.size > SEASONS_MAX) return null;
    }
  }
  return [...seasons].sort((a, b) => a - b);
}

export function seasonsLabel(seasons: number[] | undefined): string {
  if (!seasons?.length) return "";
  return `Season${seasons.length > 1 ? "s" : ""} ${seasons.join(", ")}`;
}
