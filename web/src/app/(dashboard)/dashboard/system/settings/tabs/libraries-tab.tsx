"use client";
import * as React from "react";
import { Plus, Trash2, ChevronUp, ChevronDown } from "lucide-react";
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { OverrideMarker } from "../_marker";
import { newRowKey, type AnyObj, type Keyed, type SetPath } from "../_shared";
import { PruneSettings } from "./prune-settings";
const FIRST_NAMING = [
  ["show_folder_format", "Show folder format", "{title} ({year}) {provider_tag}"],
  ["season_folder_format", "Season folder format", "Season {season_number}"],
] as const;

const LAST_NAMING = [
  ["movie_folder_format", "Movie folder format", "{title} ({year}) {provider_tag}"],
  ["movie_file_format", "Movie filename format", "{title} ({year}){suffix}"],
] as const;

const TOKEN_GROUPS = [
  {
    heading: "Show & movie folders",
    scope: "show_folder_format, movie_folder_format",
    tokens: [
      [
        "{title}",
        "Media title. Use {movie_title} or {show_title} as aliases inside their file format.",
      ],
      ["{year}", "Release year. Empty for shows without a known premiere year."],
      ["{imdb_id}", "Raw IMDb ID (tt1234567). Empty if not resolved."],
      ["{provider}", "Metadata source that supplied this item: imdb, tmdb, or tvdb."],
      ["{provider_id}", "That provider's own ID for the item (e.g. 12345), stringified."],
      [
        "{provider_tag}",
        "Preferred bracketed IMDb tag, e.g. [imdb-tt1234567]. Falls back to [{provider}id-{provider_id}] when IMDb is missing.",
      ],
    ],
  },
  {
    heading: "Season folder",
    scope: "season_folder_format",
    tokens: [
      ["{season_number}", "Season number as integer (1, 2, 10)."],
      [
        "{season_number_00}",
        "Zero-padded 2-digit season (01, 02, 10). Equivalent to {season_number:02d}.",
      ],
    ],
  },
  {
    heading: "Episode filename",
    scope: "episode_file_format",
    tokens: [
      ["{show_title}", "Show title."],
      ["{season_number}", "Season as integer."],
      ["{season_number_00}", "Zero-padded 2-digit season."],
      ["{episode_number}", "Episode as integer."],
      ["{episode_number_00}", "Zero-padded 2-digit episode."],
      ["{year}", "Show premiere year."],
      ["{provider_tag}", "Bracketed provider match ID (see folder tokens above)."],
      ["{quality}", "Rendered quality label, e.g. 1080p, 4K. Empty for unknown."],
      ["{variant}", "User-entered variant (e.g. director-cut). Empty when none."],
      ["{codec}", "Normalised video codec (h264, h265, av1, ...). Empty when unknown."],
      ["{hdr}", "Literal 'hdr' when the file is HDR, empty otherwise."],
      ["{source}", "Normalised source (bluray, web, remux, hdtv, ...). Empty when unknown."],
      ["{extra}", "Auto collision discriminator (e.g. '2', '3'). Empty in normal cases."],
      [
        "{suffix}",
        "Pre-formatted ' - 1080p [h265-director-cut]' style suffix combining quality + codec + variant + extra. Empty when none.",
      ],
    ],
  },
  {
    heading: "Movie filename",
    scope: "movie_file_format",
    tokens: [
      ["{title} / {movie_title}", "Movie title."],
      ["{year}", "Release year."],
      ["{provider_tag}", "Bracketed provider match ID (see folder tokens above)."],
      ["{quality}", "Rendered quality label."],
      ["{variant}", "User-entered variant (e.g. director-cut)."],
      ["{codec}", "Normalised video codec (h264, h265, av1, ...)."],
      ["{hdr}", "Literal 'hdr' or empty."],
      ["{source}", "Normalised source (bluray, web, remux, ...)."],
      ["{extra}", "Auto collision discriminator (e.g. '2', '3')."],
      ["{suffix}", "Pre-formatted quality/codec/variant/extra suffix."],
    ],
  },
] as const;

export function LibrariesTab({
  misc,
  setMiscPath,
  prune,
  setPrunePath,
  active,
  dirty,
}: {
  misc: AnyObj;
  setMiscPath: SetPath;
  prune: AnyObj;
  setPrunePath: SetPath;
  active: boolean;
  dirty: boolean;
}) {
  const m = misc;
  const naming = (m.naming ?? {}) as AnyObj;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle>Libraries</CardTitle>
          <CardDescription>Named library roots for shows and movies.</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="space-y-4">
            {(["show", "movie"] as const).map((kind) => {
              const libKey = `${kind}_libraries`;
              const dirKey = `${kind}_directory`;
              const libs = (m[libKey] as Keyed<{ name: string; path: string }>[] | undefined) ?? [];
              return (
                <div key={kind} className="space-y-3">
                  <Label>
                    {kind === "show" ? "Show Libraries" : "Movie Libraries"}
                    <OverrideMarker path={["misc", libKey]} />
                  </Label>
                  <div className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-3 lg:flex-row lg:items-center lg:gap-2 lg:rounded-none lg:border-0 lg:bg-transparent lg:p-0">
                    <div className="hidden w-5 shrink-0 lg:block" />
                    <div className="flex flex-col gap-1 lg:max-w-[200px] lg:flex-none">
                      <span className="text-xs text-muted-foreground lg:hidden">Name</span>
                      <Input aria-label="Name" value="Default" disabled />
                    </div>
                    <div className="flex flex-col gap-1 lg:flex-1">
                      <span className="text-xs text-muted-foreground lg:hidden">Path</span>
                      <Input
                        aria-label={
                          kind === "show" ? "Default show directory" : "Default movie directory"
                        }
                        value={String(m[dirKey] ?? "")}
                        onChange={(e) => setMiscPath([dirKey], e.target.value)}
                      />
                    </div>
                    <div className="hidden h-8 w-8 shrink-0 lg:block" />
                  </div>
                  {libs.map((library, i) => {
                    const moveLib = (from: number, to: number) => {
                      if (to < 0 || to >= libs.length) return;
                      const next = [...libs];
                      const [moved] = next.splice(from, 1);
                      next.splice(to, 0, moved!);
                      setMiscPath([libKey], next);
                    };
                    return (
                      <div
                        key={library._key}
                        className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-3 lg:flex-row lg:items-center lg:gap-2 lg:rounded-none lg:border-0 lg:bg-transparent lg:p-0"
                      >
                        <div className="flex items-center gap-1 lg:contents">
                          <div className="flex items-center gap-1 lg:flex-col lg:gap-0.5">
                            <Button
                              variant="ghost"
                              size="icon"
                              disabled={i === 0}
                              onClick={() => moveLib(i, i - 1)}
                              title="Move up"
                              className="lg:h-5 lg:w-5 coarse:min-h-11 coarse:min-w-11"
                            >
                              <ChevronUp />
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              disabled={i === libs.length - 1}
                              onClick={() => moveLib(i, i + 1)}
                              title="Move down"
                              className="lg:h-5 lg:w-5 coarse:min-h-11 coarse:min-w-11"
                            >
                              <ChevronDown />
                            </Button>
                          </div>
                          <span className="text-sm font-medium lg:hidden">Library {i + 1}</span>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={() =>
                              setMiscPath(
                                [libKey],
                                libs.filter((_, j) => j !== i),
                              )
                            }
                            title="Delete"
                            className="ml-auto lg:order-last lg:ml-0"
                          >
                            <Trash2 className="h-4 w-4 text-muted-foreground" />
                          </Button>
                        </div>
                        <div className="flex flex-col gap-1 lg:max-w-[200px] lg:flex-none">
                          <span className="text-xs text-muted-foreground lg:hidden">Name</span>
                          <Input
                            aria-label="Name"
                            value={library.name}
                            onChange={(e) => {
                              const next = [...libs];
                              next[i] = { ...next[i]!, name: e.target.value };
                              setMiscPath([libKey], next);
                            }}
                            placeholder="Name"
                          />
                        </div>
                        <div className="flex flex-col gap-1 lg:flex-1">
                          <span className="text-xs text-muted-foreground lg:hidden">Path</span>
                          <Input
                            aria-label="Path"
                            value={library.path}
                            onChange={(e) => {
                              const next = [...libs];
                              next[i] = { ...next[i]!, path: e.target.value };
                              setMiscPath([libKey], next);
                            }}
                            placeholder="Path"
                          />
                        </div>
                      </div>
                    );
                  })}
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-1"
                    onClick={() =>
                      setMiscPath([libKey], [...libs, { _key: newRowKey(), name: "", path: "" }])
                    }
                  >
                    <Plus className="h-4 w-4" />
                    Add {kind === "show" ? "Show" : "Movie"} Library
                  </Button>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Naming</CardTitle>
          <CardDescription>
            Templates applied to newly imported files and folders. Invalid path characters are
            removed automatically.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid gap-4 lg:grid-cols-2">
            {FIRST_NAMING.map(([k, label, placeholder]) => (
              <div key={k} className="space-y-2">
                <Label>
                  {label}
                  <OverrideMarker path={["misc", "naming", k]} />
                </Label>
                <Input
                  aria-label={label}
                  value={String(naming[k] ?? "")}
                  onChange={(e) => setMiscPath(["naming", k], e.target.value)}
                  placeholder={placeholder}
                />
              </div>
            ))}
            <div className="space-y-2 lg:col-span-2">
              <Label>
                Episode filename format
                <OverrideMarker path={["misc", "naming", "episode_file_format"]} />
              </Label>
              <Input
                aria-label="Episode filename format"
                value={String(naming.episode_file_format ?? "")}
                onChange={(e) => setMiscPath(["naming", "episode_file_format"], e.target.value)}
                placeholder="{show_title} S{season_number:02d}E{episode_number:02d}{suffix}"
              />
            </div>
            {LAST_NAMING.map(([k, label, placeholder]) => (
              <div key={k} className="space-y-2">
                <Label>
                  {label}
                  <OverrideMarker path={["misc", "naming", k]} />
                </Label>
                <Input
                  aria-label={label}
                  value={String(naming[k] ?? "")}
                  onChange={(e) => setMiscPath(["naming", k], e.target.value)}
                  placeholder={placeholder}
                />
              </div>
            ))}
          </div>
          <Separator className="my-6" />
          <div className="space-y-4">
            <div>
              <h4 className="text-sm font-semibold">Available tokens</h4>
              <p className="text-xs text-muted-foreground">
                Wrap a token in <code className="font-mono">{"{...}"}</code> to insert its value.
                Numeric tokens support Python format specs (e.g.{" "}
                <code className="font-mono">{"{season_number:02d}"}</code>).
              </p>
            </div>
            {TOKEN_GROUPS.map((group) => (
              <div key={group.heading} className="space-y-2">
                <div>
                  <p className="text-sm font-medium">{group.heading}</p>
                  <p className="font-mono text-xs text-muted-foreground">{group.scope}</p>
                </div>
                <dl className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[max-content_1fr]">
                  {group.tokens.map(([token, desc]) => (
                    <React.Fragment key={token}>
                      <dt className="font-mono text-foreground">{token}</dt>
                      <dd className="text-muted-foreground">{desc}</dd>
                    </React.Fragment>
                  ))}
                </dl>
              </div>
            ))}
            <p className="text-xs text-muted-foreground">
              Reserved/invalid path characters are stripped automatically. Empty renders fall back
              to the default template.
            </p>
          </div>
        </CardContent>
      </Card>
      <PruneSettings prune={prune} setPrunePath={setPrunePath} active={active} dirty={dirty} />
    </div>
  );
}
