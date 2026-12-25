"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";

import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { getMovieFacets, getMovieLibraries } from "@/lib/api/gen/endpoints/movies/movies";
import { getShowFacets, getShowLibraries } from "@/lib/api/gen/endpoints/shows/shows";

const KINDS = {
  movie: { label: "All movie libraries", libraries: getMovieLibraries, facets: getMovieFacets },
  show: { label: "All show libraries", libraries: getShowLibraries, facets: getShowFacets },
};

/** Select the libraries that a user can see. `null` means each library. */
export function LibraryLimit({
  kind,
  value,
  onChange,
  disabled,
}: {
  kind: keyof typeof KINDS;
  value: string[] | null;
  onChange: (value: string[] | null) => void;
  disabled: boolean;
}) {
  const id = React.useId();
  const { label, libraries, facets } = KINDS[kind];
  const names = useQuery({
    queryKey: [kind, "library-names"],
    queryFn: async ({ signal }) => {
      // A title can stay in a library that is not in the settings any more.
      const [configured, used] = await Promise.all([libraries({ signal }), facets({ signal })]);
      return [...configured.map((library) => library.name), ...(used.libraries ?? [])];
    },
    enabled: value !== null,
  });
  const options = [...new Set(["Default", ...(names.data ?? []), ...(value ?? [])])].sort();

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-4">
        <Label htmlFor={id}>{label}</Label>
        <Switch
          id={id}
          checked={value === null}
          disabled={disabled}
          onCheckedChange={(all) => onChange(all ? null : [])}
        />
      </div>
      {value !== null && (
        <div className="grid gap-2 sm:grid-cols-2" role="group" aria-label={label}>
          {names.isError && (
            <p role="alert" className="text-xs text-destructive sm:col-span-2">
              The libraries could not be loaded.
            </p>
          )}
          {options.map((name) => (
            <Label key={name} className="gap-2 font-normal coarse:min-h-11">
              <Checkbox
                checked={value.includes(name)}
                disabled={disabled}
                onCheckedChange={(on) =>
                  onChange(on ? [...value, name] : value.filter((other) => other !== name))
                }
              />
              <span className="min-w-0 break-words">{name}</span>
            </Label>
          ))}
        </div>
      )}
    </div>
  );
}
