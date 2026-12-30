import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

export const emptyFilters = {
  filter_text: "",
  filter_source: "",
  max_age_days: "",
  min_bytes: "",
  max_bytes: "",
  seeders: "",
  match_fields: "",
};

type Filters = typeof emptyFilters;

export function ReleaseFilters({
  value,
  onChange,
  fileNames,
}: {
  value: Filters;
  onChange: (next: Filters) => void;
  fileNames: boolean;
}) {
  function set(key: keyof Filters, next: string) {
    onChange({ ...value, [key]: next });
  }

  return (
    <details className="min-w-0">
      <summary className="w-fit cursor-pointer text-sm font-medium coarse:min-h-11 coarse:leading-[44px]">
        Local filters{Object.values(value).some(Boolean) ? " (active)" : ""}
      </summary>
      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="grid gap-1.5 sm:col-span-2">
          <Label htmlFor="release-filter">Words and phrases</Label>
          <Input
            id="release-filter"
            maxLength={256}
            placeholder={'"web dl" 1080p|2160p -cam rem*'}
            value={value.filter_text}
            onChange={(e) => set("filter_text", e.target.value)}
          />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="release-fields">Match in</Label>
          <Select
            value={value.match_fields || "title"}
            onValueChange={(v) => set("match_fields", v === "title" ? "" : v)}
          >
            <SelectTrigger id="release-fields" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="title">Title only</SelectItem>
              <SelectItem value="files" disabled={!fileNames}>
                Video names
              </SelectItem>
              <SelectItem value="all" disabled={!fileNames}>
                Title and video names
              </SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="release-source">Source</Label>
          <Input
            id="release-source"
            placeholder="Any site"
            maxLength={128}
            value={value.filter_source}
            onChange={(e) => set("filter_source", e.target.value)}
          />
        </div>
        {(
          [
            ["max_age_days", "Maximum age (days)"],
            ["min_bytes", "Minimum bytes"],
            ["max_bytes", "Maximum bytes"],
          ] as const
        ).map(([key, label]) => (
          <div className="grid gap-1.5" key={key}>
            <Label htmlFor={key}>{label}</Label>
            <Input
              id={key}
              type="number"
              min={0}
              max={key === "max_age_days" ? 365000 : Number.MAX_SAFE_INTEGER}
              step={1}
              placeholder="Any"
              value={value[key]}
              onChange={(e) => set(key, e.target.value)}
            />
          </div>
        ))}
        <div className="grid gap-1.5">
          <Label htmlFor="release-seeders">Seeder count</Label>
          <Select
            value={value.seeders || "any"}
            onValueChange={(v) => set("seeders", v === "any" ? "" : v)}
          >
            <SelectTrigger id="release-seeders" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="any">Any</SelectItem>
              <SelectItem value="known">Known</SelectItem>
              <SelectItem value="unknown">Unknown</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        These filters apply on this server. Sites receive only the search query.
        {!fileNames && " To match video names, enable file name indexing in Settings → Indexers."}
      </p>
    </details>
  );
}
