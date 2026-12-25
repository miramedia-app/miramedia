"use client";

import * as React from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { OverrideMarker } from "./_marker";
import { OverrideCtx, getAt, type AnyObj, type SetPath } from "./_shared";

/**
 * A number setting. An empty field means the default of the configuration
 * file, which the placeholder shows. The server clamps a number to its limits.
 */
export function NumberField({
  label,
  path,
  section,
  set,
  hint,
  ...limits
}: {
  label: string;
  /** Full path of the setting. The first part names `section`. */
  path: string[];
  section: AnyObj;
  set: SetPath;
  hint?: React.ReactNode;
  min?: number;
  max?: number;
  step?: number | "any";
}) {
  const id = React.useId();
  const defaults = React.useContext(OverrideCtx)?.defaults;
  const key = path.slice(1);
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>
        {label}
        <OverrideMarker path={path} />
      </Label>
      <Input
        id={id}
        type="number"
        value={String(getAt(section, key) ?? "")}
        onChange={(e) => set(key, e.target.value === "" ? null : Number(e.target.value))}
        placeholder={String(getAt(defaults, path) ?? "")}
        {...limits}
      />
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
