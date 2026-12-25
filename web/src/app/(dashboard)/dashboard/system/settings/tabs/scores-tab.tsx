"use client";

import { Plus, Trash2 } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Separator } from "@/components/ui/separator";
import { Button } from "@/components/ui/button";
import { ScoringPreview } from "@/components/system/scoring-preview";
import {
  renameRuleInRulesets,
  referencedRuleNames,
  definedRuleNames,
  selectableRuleNames,
  isOrphanedRule,
} from "@/lib/indexers";
import { NumberField } from "../_fields";
import { OverrideMarker } from "../_marker";
import { csvToArray, newRowKey, type AnyObj, type Keyed, type SetPath } from "../_shared";

type Opt = {
  name?: string;
  keywords?: string[];
  score_modifier?: number;
  enabled?: boolean;
};

type Rule = {
  name?: string;
  keywords?: string[];
  flags?: string[];
  score_modifier?: number;
  enabled?: boolean;
};

type Ruleset = {
  name?: string;
  libraries?: string[];
  rule_names?: string[];
};

const OPTION_SECTIONS = [
  {
    key: "quality_options",
    title: "Quality Rules",
    desc: "Allowed qualities. List order sets dropdown display order and tie-breaks when a title matches multiple options. The score adds to a matched result's rank. Disabling an option excludes its torrents from matching AND removes it from per-show/movie dropdowns. At least one must be enabled.",
    placeholder: "2160p, 4k, uhd, ...",
    addLabel: "Add Quality Option",
  },
  {
    key: "codec_options",
    title: "Codec Rules",
    desc: "Allowed codecs. Same semantics as quality options. At least one must be enabled.",
    placeholder: "h265, hevc, x265, ...",
    addLabel: "Add Codec Option",
  },
] as const;

const RULE_SECTIONS = [
  {
    key: "title_scoring_rules",
    title: "Title Rules",
    desc: "Match keywords in torrent titles to adjust scores. Negative scores reject results.",
    keywordsField: "keywords" as const,
    placeholder: "keyword1, keyword2, ...",
    addLabel: "Add Title Rule",
  },
  {
    key: "indexer_flag_scoring_rules",
    title: "Flag Rules",
    desc: "Match indexer flags (freeleech, nuked, etc.) to adjust scores.",
    keywordsField: "flags" as const,
    placeholder: "freeleech, nuked, ...",
    addLabel: "Add Flag Rule",
  },
] as const;

export function ScoresTab({
  indexers,
  setIndexersPath,
}: {
  indexers: AnyObj;
  setIndexersPath: SetPath;
}) {
  const ind = indexers;
  const rulesets = (ind.scoring_rule_sets as Ruleset[]) ?? [];
  // A rule only fires when a ruleset lists it by name — an unreferenced rule
  // saves fine but never touches a real search.
  const referenced = referencedRuleNames(rulesets);
  const defined = definedRuleNames(
    ind.title_scoring_rules as Keyed<Rule>[] | undefined,
    ind.indexer_flag_scoring_rules as Keyed<Rule>[] | undefined,
  );
  // Stale references (rule deleted, ruleset still lists it) stay selectable so
  // they remain visible and removable instead of disappearing silently.
  return (
    <div className="space-y-8">
      <section className="space-y-4">
        <div className="space-y-4">
          <Card>
            <CardHeader>
              <CardTitle>Score Settings</CardTitle>
              <CardDescription>
                Global filters and bonuses applied to all torrent results.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
                <NumberField
                  label="Minimum Seeders"
                  path={["indexers", "minimum_seeders"]}
                  section={indexers}
                  set={setIndexersPath}
                  hint="Reject torrents with fewer seeders (0 = no minimum)"
                  min={0}
                />
                <NumberField
                  label="Maximum Seeders"
                  path={["indexers", "maximum_seeders"]}
                  section={indexers}
                  set={setIndexersPath}
                  hint="Reject torrents with more seeders (0 = no maximum)"
                  min={0}
                />
              </div>
              <Separator />
              <div className="grid gap-4 md:grid-cols-2">
                <div className="space-y-2">
                  <Label>
                    Preferred Languages
                    <OverrideMarker path={["indexers", "preferred_languages"]} />
                  </Label>
                  <Input
                    aria-label="Preferred Languages"
                    value={
                      Array.isArray(ind.preferred_languages)
                        ? (ind.preferred_languages as string[]).join(", ")
                        : ""
                    }
                    onChange={(e) =>
                      setIndexersPath(["preferred_languages"], csvToArray(e.target.value))
                    }
                    placeholder="english, eng, ..."
                  />
                  <p className="text-xs text-muted-foreground">
                    Boost score (+100) for titles matching these keywords
                  </p>
                </div>
                <div className="space-y-2">
                  <Label>
                    Rejected Languages
                    <OverrideMarker path={["indexers", "rejected_languages"]} />
                  </Label>
                  <Input
                    aria-label="Rejected Languages"
                    value={
                      Array.isArray(ind.rejected_languages)
                        ? (ind.rejected_languages as string[]).join(", ")
                        : ""
                    }
                    onChange={(e) =>
                      setIndexersPath(["rejected_languages"], csvToArray(e.target.value))
                    }
                    placeholder="french, german, ..."
                  />
                  <p className="text-xs text-muted-foreground">
                    Heavily penalize (-10000) titles matching these keywords
                  </p>
                </div>
              </div>
              <Separator />
              <div className="grid gap-4 md:grid-cols-2">
                <NumberField
                  label="Min Size (MB)"
                  path={["indexers", "min_size_mb"]}
                  section={indexers}
                  set={setIndexersPath}
                  hint="Reject results smaller than this. 0 = no minimum."
                  min={0}
                />
                <NumberField
                  label="Max Size (MB)"
                  path={["indexers", "max_size_mb"]}
                  section={indexers}
                  set={setIndexersPath}
                  hint="Reject results larger than this. 0 = no maximum."
                  min={0}
                />
              </div>
              <Separator />
              <div className="grid gap-4 md:grid-cols-2">
                <NumberField
                  label="Recency Bonus"
                  path={["indexers", "recency_bonus"]}
                  section={indexers}
                  set={setIndexersPath}
                  min={0}
                />
                <NumberField
                  label="Recency Decay (days)"
                  path={["indexers", "recency_decay_days"]}
                  section={indexers}
                  set={setIndexersPath}
                  min={0}
                />
              </div>
            </CardContent>
          </Card>

          {OPTION_SECTIONS.map(({ key, title, desc, placeholder, addLabel }) => {
            const options = (ind[key] as Keyed<Opt>[]) ?? [];
            const enabledCount = options.filter((o) => o.enabled !== false).length;
            const move = (from: number, to: number) => {
              if (to < 0 || to >= options.length) return;
              const next = [...options];
              const [moved] = next.splice(from, 1);
              next.splice(to, 0, moved!);
              setIndexersPath([key], next);
            };
            return (
              <Card key={key}>
                <CardHeader>
                  <CardTitle>
                    {title}
                    <OverrideMarker path={["indexers", key]} />
                  </CardTitle>
                  <CardDescription>{desc}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {options.map((opt, i) => {
                    const isLastEnabled = opt.enabled !== false && enabledCount === 1;
                    return (
                      <div
                        key={opt._key}
                        className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-3 lg:flex-row lg:items-center lg:gap-2 lg:rounded-none lg:border-0 lg:bg-transparent lg:p-0"
                      >
                        <div className="flex items-center gap-1 lg:contents">
                          <div className="flex items-center gap-1 lg:flex-col lg:gap-0.5">
                            <Button
                              variant="ghost"
                              size="icon"
                              disabled={i === 0}
                              onClick={() => move(i, i - 1)}
                              title="Move up"
                              className="h-8 w-8 lg:h-5 lg:w-5"
                            >
                              ▲
                            </Button>
                            <Button
                              variant="ghost"
                              size="icon"
                              disabled={i === options.length - 1}
                              onClick={() => move(i, i + 1)}
                              title="Move down"
                              className="h-8 w-8 lg:h-5 lg:w-5"
                            >
                              ▼
                            </Button>
                          </div>
                          <span className="text-sm font-medium lg:hidden">Option {i + 1}</span>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={() =>
                              setIndexersPath(
                                [key],
                                options.filter((_, j) => j !== i),
                              )
                            }
                            title="Delete"
                            className="ml-auto lg:order-last lg:ml-0"
                          >
                            <Trash2 className="h-4 w-4 text-muted-foreground" />
                          </Button>
                        </div>
                        <div className="flex flex-col gap-1 lg:max-w-[180px] lg:flex-none">
                          <span className="text-xs text-muted-foreground lg:hidden">Name</span>
                          <Input
                            aria-label="Option name"
                            value={opt.name ?? ""}
                            onChange={(e) => {
                              const next = [...options];
                              next[i] = { ...next[i], name: e.target.value };
                              setIndexersPath([key], next);
                            }}
                            placeholder="Option name"
                          />
                        </div>
                        <div className="flex flex-col gap-1 lg:flex-1">
                          <span className="text-xs text-muted-foreground lg:hidden">Keywords</span>
                          <Input
                            aria-label="Keywords"
                            value={Array.isArray(opt.keywords) ? opt.keywords.join(", ") : ""}
                            onChange={(e) => {
                              const next = [...options];
                              next[i] = { ...next[i], keywords: csvToArray(e.target.value) };
                              setIndexersPath([key], next);
                            }}
                            placeholder={placeholder}
                          />
                        </div>
                        <div className="flex items-end gap-4 lg:contents">
                          <div className="flex flex-col gap-1 lg:max-w-[100px] lg:flex-none">
                            <span className="text-xs text-muted-foreground lg:hidden">Score</span>
                            <Input
                              aria-label="Score"
                              type="number"
                              value={Number(opt.score_modifier ?? 0)}
                              onChange={(e) => {
                                const next = [...options];
                                next[i] = {
                                  ...next[i],
                                  score_modifier: Number(e.target.value) || 0,
                                };
                                setIndexersPath([key], next);
                              }}
                              placeholder="Score"
                              title="Score added to a matched result. Higher = preferred."
                              className="w-24 lg:w-auto"
                            />
                          </div>
                          <div className="flex h-9 items-center gap-1.5">
                            <Switch
                              aria-label={`Use ${opt.name || "option"}`}
                              checked={opt.enabled !== false}
                              disabled={isLastEnabled}
                              onCheckedChange={(v) => {
                                const next = [...options];
                                next[i] = { ...next[i], enabled: v };
                                setIndexersPath([key], next);
                              }}
                            />
                            <Label className="text-xs">
                              Enabled <OverrideMarker path={["indexers", key]} />
                            </Label>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-1"
                    onClick={() =>
                      setIndexersPath(
                        [key],
                        [
                          ...options,
                          {
                            _key: newRowKey(),
                            name: "",
                            keywords: [],
                            score_modifier: 0,
                            enabled: true,
                          },
                        ],
                      )
                    }
                  >
                    <Plus className="h-4 w-4" />
                    {addLabel}
                  </Button>
                </CardContent>
              </Card>
            );
          })}

          {RULE_SECTIONS.map(({ key, title, desc, keywordsField, placeholder, addLabel }) => {
            const rules = (ind[key] as Keyed<Rule>[]) ?? [];
            return (
              <Card key={key}>
                <CardHeader>
                  <CardTitle>
                    {title}
                    <OverrideMarker path={["indexers", key]} />
                  </CardTitle>
                  <CardDescription>{desc}</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  {rules.map((rule, i) => (
                    <div key={rule._key} className="space-y-1">
                      <div className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-3 lg:flex-row lg:items-center lg:gap-2 lg:rounded-none lg:border-0 lg:bg-transparent lg:p-0">
                        <div className="flex items-center gap-1 lg:contents">
                          <span className="text-sm font-medium lg:hidden">Rule {i + 1}</span>
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={() =>
                              setIndexersPath(
                                [key],
                                rules.filter((_, j) => j !== i),
                              )
                            }
                            title="Delete"
                            className="ml-auto lg:order-last lg:ml-0"
                          >
                            <Trash2 className="h-4 w-4 text-muted-foreground" />
                          </Button>
                        </div>
                        <div className="flex flex-col gap-1 lg:max-w-[150px] lg:flex-none">
                          <span className="text-xs text-muted-foreground lg:hidden">Name</span>
                          <Input
                            aria-label="Rule name"
                            value={rule.name ?? ""}
                            onChange={(e) => {
                              const oldName = rule.name ?? "";
                              const newName = e.target.value;
                              const next = [...rules];
                              next[i] = { ...next[i], name: newName };
                              setIndexersPath([key], next);
                              const otherKey =
                                key === "title_scoring_rules"
                                  ? "indexer_flag_scoring_rules"
                                  : "title_scoring_rules";
                              const nameSharedElsewhere =
                                rules.some((r, j) => j !== i && (r.name ?? "") === oldName) ||
                                ((ind[otherKey] as Keyed<Rule>[]) ?? []).some(
                                  (r) => (r.name ?? "") === oldName,
                                );
                              if (oldName && !nameSharedElsewhere) {
                                setIndexersPath(
                                  ["scoring_rule_sets"],
                                  renameRuleInRulesets(rulesets, oldName, newName),
                                );
                              }
                            }}
                            placeholder="Rule name"
                          />
                        </div>
                        <div className="flex flex-col gap-1 lg:flex-1">
                          <span className="text-xs text-muted-foreground lg:hidden">Keywords</span>
                          <Input
                            aria-label="Keywords"
                            value={
                              Array.isArray((rule as AnyObj)[keywordsField])
                                ? ((rule as AnyObj)[keywordsField] as string[]).join(", ")
                                : ""
                            }
                            onChange={(e) => {
                              const next = [...rules];
                              next[i] = {
                                ...next[i],
                                [keywordsField]: csvToArray(e.target.value),
                              };
                              setIndexersPath([key], next);
                            }}
                            placeholder={placeholder}
                          />
                        </div>
                        <div className="flex items-end gap-4 lg:contents">
                          <div className="flex flex-col gap-1 lg:max-w-[100px] lg:flex-none">
                            <span className="text-xs text-muted-foreground lg:hidden">Score</span>
                            <Input
                              aria-label="Score"
                              type="number"
                              value={Number(rule.score_modifier ?? 0)}
                              onChange={(e) => {
                                const next = [...rules];
                                next[i] = {
                                  ...next[i],
                                  score_modifier: Number(e.target.value) || 0,
                                };
                                setIndexersPath([key], next);
                              }}
                              className="w-24 lg:w-auto"
                              placeholder="Score"
                            />
                          </div>
                          <div className="flex h-9 items-center gap-1.5">
                            <Switch
                              aria-label={`Use ${rule.name || "rule"}`}
                              checked={rule.enabled !== false}
                              onCheckedChange={(v) => {
                                const next = [...rules];
                                next[i] = { ...next[i], enabled: v };
                                setIndexersPath([key], next);
                              }}
                            />
                            <Label className="text-xs">
                              Enabled <OverrideMarker path={["indexers", key]} />
                            </Label>
                          </div>
                        </div>
                      </div>
                      {isOrphanedRule(rule, referenced) ? (
                        <p className="text-xs text-warning">
                          Not in any ruleset — this rule has no effect on searches. Add it under
                          Score Rulesets below.
                        </p>
                      ) : null}
                    </div>
                  ))}
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-1"
                    onClick={() =>
                      setIndexersPath(
                        [key],
                        [
                          ...rules,
                          {
                            _key: newRowKey(),
                            name: "",
                            [keywordsField]: [],
                            score_modifier: 0,
                            enabled: true,
                          },
                        ],
                      )
                    }
                  >
                    <Plus className="h-4 w-4" />
                    {addLabel}
                  </Button>
                </CardContent>
              </Card>
            );
          })}

          <Card>
            <CardHeader>
              <CardTitle>Score Rulesets</CardTitle>
              <CardDescription>
                Group rules and assign them to libraries. Use ALL_TV or ALL_MOVIES for broad
                targeting.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              {rulesets.map((rs, i, all) => (
                <div key={i} className="space-y-2 rounded-md border p-3">
                  <div className="flex items-center gap-2">
                    <Input
                      value={rs.name ?? ""}
                      onChange={(e) => {
                        const next = [...all];
                        next[i] = { ...next[i], name: e.target.value };
                        setIndexersPath(["scoring_rule_sets"], next);
                      }}
                      placeholder="Ruleset name"
                      className="max-w-[200px]"
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      title="Delete"
                      aria-label={`Delete ruleset ${rs.name || i + 1}`}
                      onClick={() =>
                        setIndexersPath(
                          ["scoring_rule_sets"],
                          all.filter((_, j) => j !== i),
                        )
                      }
                    >
                      <Trash2 className="h-4 w-4 text-muted-foreground" />
                    </Button>
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">
                      Libraries (comma-separated: ALL_TV, ALL_MOVIES, or library names)
                      <OverrideMarker path={["indexers", "scoring_rule_sets"]} />
                    </Label>
                    <Input
                      aria-label="Libraries (comma-separated: ALL_TV, ALL_MOVIES, or library names)"
                      value={Array.isArray(rs.libraries) ? rs.libraries.join(", ") : ""}
                      onChange={(e) => {
                        const next = [...all];
                        next[i] = {
                          ...next[i],
                          libraries: csvToArray(e.target.value),
                        };
                        setIndexersPath(["scoring_rule_sets"], next);
                      }}
                      placeholder="ALL_TV, ALL_MOVIES"
                    />
                  </div>
                  <div className="space-y-1">
                    <Label className="text-xs">
                      Rules (only selected rules are applied to searches)
                      <OverrideMarker path={["indexers", "scoring_rule_sets"]} />
                    </Label>
                    <div className="flex flex-wrap gap-1.5">
                      {selectableRuleNames(defined, rs).map((name) => {
                        const selected = (rs.rule_names ?? []).includes(name);
                        return (
                          <Button
                            key={name}
                            type="button"
                            size="sm"
                            variant={selected ? "default" : "outline"}
                            className="h-7 px-2 text-xs"
                            onClick={() => {
                              const current = rs.rule_names ?? [];
                              const next = [...all];
                              next[i] = {
                                ...next[i],
                                rule_names: selected
                                  ? current.filter((n) => n !== name)
                                  : [...current, name],
                              };
                              setIndexersPath(["scoring_rule_sets"], next);
                            }}
                          >
                            {name}
                          </Button>
                        );
                      })}
                      {selectableRuleNames(defined, rs).length === 0 ? (
                        <p className="text-xs text-muted-foreground">No named rules defined yet.</p>
                      ) : null}
                    </div>
                  </div>
                </div>
              ))}
              <Button
                variant="outline"
                size="sm"
                className="gap-1"
                onClick={() =>
                  setIndexersPath(
                    ["scoring_rule_sets"],
                    [
                      ...((ind.scoring_rule_sets as Ruleset[]) ?? []),
                      { name: "", libraries: [], rule_names: [] },
                    ],
                  )
                }
              >
                <Plus className="h-4 w-4" />
                Add Ruleset
              </Button>
            </CardContent>
          </Card>
          <ScoringPreview />
        </div>
      </section>
    </div>
  );
}
