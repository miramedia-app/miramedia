"use client";
import type * as React from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";
import { OverrideMarker } from "../_marker";
import type { SetPath } from "../_shared";

/**
 * Switch row in the Torrents tab style: label and help on the left, switch on the right.
 * `framed` draws the bordered box; leave it off inside an already bordered section.
 */
export function PolicySwitchRow({
  path,
  label,
  description,
  checked,
  setPath,
  framed = true,
  disabled,
  onEnable,
}: {
  path: string[];
  label: string;
  description?: React.ReactNode;
  checked: boolean;
  setPath: SetPath;
  framed?: boolean;
  disabled?: boolean;
  onEnable?: () => void;
}) {
  const id = path.join("-");
  return (
    <div
      className={cn(
        "flex items-center justify-between gap-4",
        framed && "rounded-md border px-4 py-3",
      )}
    >
      <div className="space-y-0.5">
        <Label htmlFor={id}>
          {label}
          <OverrideMarker path={path} />
        </Label>
        {description && <p className="text-xs text-muted-foreground">{description}</p>}
      </div>
      <Switch
        id={id}
        className="coarse:after:-inset-y-3.5"
        checked={checked}
        disabled={disabled}
        onCheckedChange={(v) => (v && onEnable ? onEnable() : setPath(path.slice(1), v))}
      />
    </div>
  );
}

export function PolicyField({
  path,
  label,
  value,
  setPath,
  options,
  optionLabels,
  description,
  min = 0,
  max,
  disabled,
  onEnable,
}: {
  path: string[];
  label: string;
  value: string | number | boolean;
  setPath: SetPath;
  options?: readonly string[];
  optionLabels?: Readonly<Record<string, string>>;
  description?: React.ReactNode;
  min?: number;
  max?: number;
  disabled?: boolean;
  onEnable?: () => void;
}) {
  const id = path.join("-");
  const relative = path.slice(1);
  const optionLabel = (v: string) =>
    optionLabels?.[v] ?? (v === "0" ? "Keep source resolution" : v);
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>
        {label}
        <OverrideMarker path={path} />
      </Label>
      {typeof value === "boolean" ? (
        <Switch
          id={id}
          className="coarse:after:-inset-y-3.5"
          checked={value}
          disabled={disabled}
          onCheckedChange={(v) => (v && onEnable ? onEnable() : setPath(relative, v))}
        />
      ) : options ? (
        <Select
          value={String(value)}
          onValueChange={(v) => setPath(relative, typeof value === "number" ? Number(v) : v)}
        >
          <SelectTrigger id={id} className="w-full">
            <SelectValue>{(v: string) => optionLabel(v)}</SelectValue>
          </SelectTrigger>
          <SelectContent>
            {options.map((v) => (
              <SelectItem key={v} value={v}>
                {optionLabel(v)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <Input
          id={id}
          type={typeof value === "number" ? "number" : "text"}
          min={min}
          max={max}
          step={typeof value === "number" ? (path.at(-1)?.endsWith("_gb") ? "any" : 1) : undefined}
          value={value}
          onChange={(e) =>
            setPath(relative, typeof value === "number" ? Number(e.target.value) : e.target.value)
          }
        />
      )}
      {description && <p className="text-xs text-muted-foreground">{description}</p>}
    </div>
  );
}

/** A bordered group of fields with a title, a help text, and an optional control. */
export function PolicySection({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className="min-w-0 space-y-3 rounded-md border px-4 py-3">
      <div className="flex items-center justify-between gap-4">
        <div className="space-y-0.5">
          <h3 className="text-sm font-medium">{title}</h3>
          <p className="text-xs text-muted-foreground">{description}</p>
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
