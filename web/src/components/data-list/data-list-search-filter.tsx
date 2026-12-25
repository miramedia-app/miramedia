"use client";
// Unified search + filter field.
//
// The free-text input is a Base UI Autocomplete (free-form text, suggestions optional) whose list
// is rendered inline inside the Popover popup; the Popover owns open/close and positioning. The
// value picker is a multi-select Base UI Combobox, also inline, with its input inside the popup.

import * as React from "react";
import { Autocomplete } from "@base-ui/react/autocomplete";
import { Combobox } from "@base-ui/react/combobox";
import { Popover as PopoverPrimitive } from "@base-ui/react/popover";
import { CheckIcon, ChevronLeftIcon, SearchIcon, XIcon } from "lucide-react";
import { ComboboxInput, ComboboxItem, ComboboxList } from "@/components/ui/combobox";
import { POPUP_MOTION } from "@/components/ui/popup-motion";
import { cn } from "@/lib/utils";
import type { ActiveFilter, FacetDef, FacetOption, FilterOperator } from "./types";

export interface DataListSearchFilterProps<T> {
  search: string;
  onSearchChange: (next: string) => void;
  facets?: FacetDef<T>[];
  filters: ActiveFilter[];
  onFiltersChange: (next: ActiveFilter[]) => void;
  placeholder?: string;
  /** Maximum search length in Unicode code points (HTML `maxLength` counts UTF-16 units). */
  maxLength?: number;
  inputRef?: React.RefObject<HTMLInputElement | null>;
  className?: string;
}

function clampCodePoints(value: string, max: number | undefined): string {
  if (max === undefined) return value;
  const codePoints = Array.from(value);
  return codePoints.length > max ? codePoints.slice(0, max).join("") : value;
}

const OPERATOR_LABEL: Record<FilterOperator, string> = {
  is: "is",
  is_not: "is not",
  includes: "is",
  excludes: "is not",
};

export function DataListSearchFilter<T>({
  search,
  onSearchChange,
  facets,
  filters,
  onFiltersChange,
  placeholder = "Search or filter…",
  maxLength,
  inputRef,
  className,
}: DataListSearchFilterProps<T>) {
  const [open, setOpen] = React.useState(false);
  const [editingFacetId, setEditingFacetId] = React.useState<string | null>(null);
  const innerRef = React.useRef<HTMLInputElement>(null);
  const ref = inputRef ?? innerRef;
  const containerRef = React.useRef<HTMLDivElement>(null);
  const clearSearchOnApply = React.useRef(false);

  function upsertFilter(facetId: string, operator: FilterOperator, values: string[]) {
    if (values.length === 0) {
      onFiltersChange(filters.filter((f) => f.facetId !== facetId));
      return;
    }
    const idx = filters.findIndex((f) => f.facetId === facetId);
    if (idx === -1) onFiltersChange([...filters, { facetId, operator, values }]);
    else {
      const next = [...filters];
      next[idx] = { facetId, operator, values };
      onFiltersChange(next);
    }
  }

  function removeFilter(facetId: string) {
    onFiltersChange(filters.filter((f) => f.facetId !== facetId));
  }

  function toggleOperator(facetId: string) {
    const idx = filters.findIndex((f) => f.facetId === facetId);
    if (idx === -1) return;
    const f = filters[idx];
    const next = [...filters];
    next[idx] = {
      ...f,
      operator:
        f.operator === "includes"
          ? "excludes"
          : f.operator === "excludes"
            ? "includes"
            : f.operator === "is"
              ? "is_not"
              : "is",
    };
    onFiltersChange(next);
  }

  function openPopover() {
    if (!open) setOpen(true);
  }

  function handleContainerMouseDown(e: React.MouseEvent<HTMLDivElement>) {
    // Only intercept clicks on the bare container (gaps); chip/button clicks bubble naturally.
    if (e.target === e.currentTarget) {
      e.preventDefault();
      ref.current?.focus();
    }
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "Escape") {
      setOpen(false);
      e.currentTarget.blur();
      return;
    }
    if (e.key === "Backspace" && search === "" && filters.length > 0) {
      e.preventDefault();
      const last = filters[filters.length - 1];
      removeFilter(last.facetId);
      return;
    }
    if (e.key === "ArrowDown" && !open) {
      setOpen(true);
    }
  }

  // Facet lookup map + per-facet option→label map. Built once per facets
  // change so chip rendering is O(filters) instead of O(filters × facets ×
  // options).
  const facetMaps = React.useMemo(() => {
    const byId = new Map<string, FacetDef<T>>();
    const optionLabelByFacet = new Map<string, Map<string, string>>();
    for (const f of facets ?? []) {
      byId.set(f.id, f);
      const labels = new Map<string, string>();
      for (const o of f.options) labels.set(o.value, o.label);
      optionLabelByFacet.set(f.id, labels);
    }
    return { byId, optionLabelByFacet };
  }, [facets]);

  const editingFacet = editingFacetId ? (facetMaps.byId.get(editingFacetId) ?? null) : null;
  const suggestionGroups = React.useMemo(
    () => buildSuggestionGroups(facets ?? [], search),
    [facets, search],
  );
  // Typed text that matches no filter is a plain text search, which applies on
  // its own: the popup has nothing to offer and would only cover the toolbar.
  const popupOpen =
    open && (editingFacet != null || suggestionGroups.length > 0 || search.trim() === "");

  function pick(item: SuggestionItem) {
    if (item.kind === "facet") {
      // The typed text only located the facet: drop it with the Apply (one request) so the next
      // Backspace removes the new chip instead of editing leftover text.
      clearSearchOnApply.current = search !== "";
      setEditingFacetId(item.facet.id);
      return;
    }
    const { facet, option } = item;
    const op = facet.defaultOperator ?? "includes";
    const existing = filters.find((f) => f.facetId === facet.id);
    const next = existing
      ? Array.from(new Set([...existing.values, option.value]))
      : [option.value];
    // Clear the typed text first so the filter change commits
    // without it (one request, not one with the text and one without).
    onSearchChange("");
    upsertFilter(facet.id, op, next);
  }

  return (
    <Autocomplete.Root
      // Free text lives in `search`; suggestions are filtered below, so Base UI neither filters nor
      // rewrites the input when an item is highlighted or pressed.
      inline
      open={popupOpen && !editingFacet}
      items={suggestionGroups}
      itemToStringValue={(item: SuggestionItem) => item.key}
      mode="none"
      filter={null}
      value={search}
      onValueChange={(next, details) => {
        if (details.reason === "input-change" || details.reason === "input-clear") {
          onSearchChange(clampCodePoints(next, maxLength));
        }
      }}
    >
      <PopoverPrimitive.Root
        open={popupOpen}
        onOpenChange={(o, details) => {
          // The popover stays open while the user works in the field itself.
          const { event } = details;
          const target = event instanceof FocusEvent ? event.relatedTarget : event.target;
          const inField = target instanceof Node && containerRef.current?.contains(target);
          if (!o && details.reason !== "escape-key" && inField) return;
          setOpen(o);
          if (!o) setEditingFacetId(null);
        }}
      >
        {/* Not a Popover trigger: that is a button, and a button must not contain an input. */}
        <div
          ref={containerRef}
          className={cn(
            "flex min-h-8 min-w-0 flex-1 flex-wrap items-center gap-1.5 rounded-md border border-input bg-background px-2.5 text-sm shadow-xs transition-colors focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/50 coarse:min-h-11",
            className,
          )}
          onMouseDown={handleContainerMouseDown}
        >
          <SearchIcon
            className="h-3.5 w-3.5 shrink-0 cursor-text text-muted-foreground"
            onMouseDown={(e) => {
              e.preventDefault();
              ref.current?.focus();
            }}
          />
          {filters.map((f) => {
            const facet = facetMaps.byId.get(f.facetId);
            if (!facet) return null;
            const optionLabels = facetMaps.optionLabelByFacet.get(f.facetId);
            const labels = f.values.slice(0, 3).map((v) => optionLabels?.get(v) ?? v);
            const overflow = f.values.length - labels.length;
            return (
              <span
                key={f.facetId}
                className="inline-flex h-6 items-center gap-1 rounded bg-muted pr-0.5 pl-1.5 text-xs coarse:h-11"
                onMouseDown={(e) => e.stopPropagation()}
              >
                <span className="font-medium">{facet.label}</span>
                <button
                  type="button"
                  className="rounded px-1 text-muted-foreground hover:bg-background hover:text-foreground coarse:h-11 coarse:min-w-8"
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleOperator(f.facetId);
                  }}
                >
                  {OPERATOR_LABEL[f.operator]}
                </button>
                <button
                  type="button"
                  className="rounded px-1 hover:bg-background coarse:h-11 coarse:min-w-11"
                  onClick={(e) => {
                    e.stopPropagation();
                    clearSearchOnApply.current = false;
                    setEditingFacetId(f.facetId);
                    setOpen(true);
                  }}
                >
                  {labels.join(", ")}
                  {overflow > 0 && <span className="text-muted-foreground"> +{overflow}</span>}
                </button>
                <button
                  type="button"
                  className="inline-flex items-center justify-center rounded p-0.5 text-muted-foreground hover:bg-background hover:text-foreground coarse:size-11"
                  onClick={(e) => {
                    e.stopPropagation();
                    removeFilter(f.facetId);
                  }}
                  aria-label={`Remove ${facet.label} filter`}
                >
                  <XIcon className="h-3 w-3" />
                </button>
              </span>
            );
          })}
          <Autocomplete.Input
            ref={ref}
            onFocus={openPopover}
            onMouseDown={(e) => {
              // Don't let the container intercept; just open + focus naturally.
              e.stopPropagation();
              openPopover();
            }}
            onKeyDown={handleKeyDown}
            aria-label={placeholder}
            placeholder={filters.length === 0 ? placeholder : ""}
            className="min-w-[80px] flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground coarse:text-base"
          />
          {(search.length > 0 || filters.length > 0) && (
            <button
              type="button"
              className="relative shrink-0 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground coarse:after:absolute coarse:after:-inset-3.5"
              onClick={(e) => {
                e.stopPropagation();
                onSearchChange("");
                onFiltersChange([]);
                ref.current?.focus();
              }}
              aria-label="Clear"
            >
              <XIcon className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <PopoverPrimitive.Portal>
          <PopoverPrimitive.Positioner
            anchor={containerRef}
            side="bottom"
            align="start"
            sideOffset={6}
            className="isolate z-50"
          >
            <PopoverPrimitive.Popup
              initialFocus={false}
              finalFocus={false}
              data-slot="data-list-search-filter-content"
              className={cn(
                POPUP_MOTION,
                "z-50 w-[min(var(--anchor-width),calc(100vw-2rem))] min-w-[min(280px,calc(100vw-2rem))] rounded-lg bg-popover p-0 text-popover-foreground shadow-md ring-1 ring-foreground/10 outline-hidden",
              )}
            >
              {editingFacet ? (
                <FacetValuePicker
                  key={editingFacet.id}
                  facet={editingFacet}
                  active={filters.find((f) => f.facetId === editingFacet.id)?.values ?? []}
                  onBack={() => setEditingFacetId(null)}
                  onApply={(values) => {
                    const op = editingFacet.defaultOperator ?? "includes";
                    if (clearSearchOnApply.current) onSearchChange("");
                    clearSearchOnApply.current = false;
                    upsertFilter(editingFacet.id, op, values);
                    setEditingFacetId(null);
                  }}
                />
              ) : (
                <FacetSuggestions filters={filters} onPick={pick} />
              )}
            </PopoverPrimitive.Popup>
          </PopoverPrimitive.Positioner>
        </PopoverPrimitive.Portal>
      </PopoverPrimitive.Root>
    </Autocomplete.Root>
  );
}

type SuggestionItem<T = unknown> =
  | { kind: "facet"; key: string; facet: FacetDef<T> }
  | { kind: "value"; key: string; facet: FacetDef<T>; option: FacetOption };

type SuggestionGroup = { value: string; items: SuggestionItem[] };

function buildSuggestionGroups<T>(facets: FacetDef<T>[], query: string): SuggestionGroup[] {
  const q = query.trim().toLowerCase();
  const hasQuery = q.length > 0;
  const facetItems: SuggestionItem[] = (
    hasQuery ? facets.filter((f) => f.label.toLowerCase().includes(q)) : facets
  ).map((facet) => ({ kind: "facet", key: `facet:${facet.id}`, facet }) as SuggestionItem);
  const valueItems: SuggestionItem[] = !hasQuery
    ? []
    : facets
        .flatMap((f) =>
          f.options
            .filter(
              (o) =>
                o.label.toLowerCase().includes(q) ||
                (o.keywords ?? []).some((k) => k.toLowerCase().includes(q)),
            )
            .map(
              (option) =>
                ({
                  kind: "value",
                  key: `value:${f.id}:${option.value}`,
                  facet: f,
                  option,
                }) as SuggestionItem,
            ),
        )
        .slice(0, 8);
  const groups: SuggestionGroup[] = [];
  if (facetItems.length > 0) groups.push({ value: "Filter by", items: facetItems });
  if (valueItems.length > 0) groups.push({ value: "Values", items: valueItems });
  return groups;
}

function FacetSuggestions({
  filters,
  onPick,
}: {
  filters: ActiveFilter[];
  onPick: (item: SuggestionItem) => void;
}) {
  return (
    <>
      <Autocomplete.Empty className="py-6 text-center text-sm text-muted-foreground empty:hidden">
        No filters available
      </Autocomplete.Empty>
      <Autocomplete.List className="no-scrollbar max-h-80 scroll-py-1 overflow-x-hidden overflow-y-auto outline-none">
        {(group: SuggestionGroup) => (
          <Autocomplete.Group
            key={group.value}
            items={group.items}
            className="p-1 not-first:border-t not-first:pt-1"
          >
            <Autocomplete.GroupLabel className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
              {group.value}
            </Autocomplete.GroupLabel>
            <Autocomplete.Collection>
              {(item: SuggestionItem) => (
                <Autocomplete.Item
                  key={item.key}
                  value={item}
                  onClick={() => onPick(item)}
                  className="relative flex cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-sm outline-hidden select-none data-highlighted:bg-muted data-highlighted:text-foreground [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4"
                >
                  {item.kind === "facet" ? (
                    <>
                      {item.facet.icon}
                      <span>{item.facet.label}</span>
                      {filters.some((f) => f.facetId === item.facet.id) && (
                        <CheckIcon className="ml-auto h-3.5 w-3.5 text-muted-foreground" />
                      )}
                    </>
                  ) : (
                    <>
                      {item.option.icon}
                      <span className="truncate text-xs text-muted-foreground">
                        {item.facet.label}
                      </span>
                      <span className="truncate">{item.option.label}</span>
                    </>
                  )}
                </Autocomplete.Item>
              )}
            </Autocomplete.Collection>
          </Autocomplete.Group>
        )}
      </Autocomplete.List>
    </>
  );
}

function matchesOption(option: FacetOption, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return (
    option.label.toLowerCase().includes(q) ||
    (option.keywords ?? []).some((k) => k.toLowerCase().includes(q))
  );
}

function FacetValuePicker<T>({
  facet,
  active,
  onBack,
  onApply,
}: {
  facet: FacetDef<T>;
  active: string[];
  onBack: () => void;
  onApply: (values: string[]) => void;
}) {
  // Click order is kept so the chip lists values the way they were picked.
  const [staged, setStaged] = React.useState<string[]>(active);
  const selected = staged.flatMap((v) => facet.options.filter((o) => o.value === v));

  return (
    <Combobox.Root
      multiple
      inline
      open
      autoHighlight
      items={facet.options}
      value={selected}
      onValueChange={(next: FacetOption[]) => {
        const values = next.map((o) => o.value);
        setStaged((prev) => [
          ...prev.filter((v) => values.includes(v)),
          ...values.filter((v) => !prev.includes(v)),
        ]);
      }}
      // Keep the typed query after toggling so several results can be picked from one search.
      onInputValueChange={(_, details) => {
        if (details.isItemPress) details.cancel();
      }}
      isItemEqualToValue={(a: FacetOption, b: FacetOption) => a.value === b.value}
      itemToStringLabel={(o: FacetOption) => o.label}
      itemToStringValue={(o: FacetOption) => o.value}
      filter={(o: FacetOption, query: string) => matchesOption(o, query)}
    >
      <div className="flex items-center gap-1 border-b px-1 py-1">
        <button
          type="button"
          className="inline-flex h-6 items-center gap-1 rounded px-1.5 text-xs text-muted-foreground hover:bg-muted coarse:h-11"
          onClick={onBack}
        >
          <ChevronLeftIcon className="h-3.5 w-3.5" />
          {facet.label}
        </button>
        <button
          type="button"
          className="ml-auto inline-flex h-6 items-center rounded px-2 text-xs font-medium text-primary hover:bg-primary/10 coarse:h-11 coarse:px-3"
          onClick={() => onApply(staged)}
        >
          Apply
        </button>
      </div>
      <div className="p-1 pb-0">
        <ComboboxInput
          showTrigger={false}
          placeholder={`Filter ${facet.label.toLowerCase()}…`}
          aria-label={`Filter ${facet.label.toLowerCase()}`}
          autoFocus
          className="h-8 rounded-lg border-input/30 bg-input/30 shadow-none"
        />
      </div>
      <Combobox.Empty className="py-6 text-center text-sm text-muted-foreground empty:hidden">
        No matches
      </Combobox.Empty>
      <ComboboxList className="max-h-72 p-1">
        {(opt: FacetOption) => (
          <ComboboxItem key={opt.value} value={opt}>
            {opt.icon}
            <span className="truncate">{opt.label}</span>
            {opt.count != null && (
              <span className="ml-auto text-xs text-muted-foreground tabular-nums">
                {opt.count}
              </span>
            )}
          </ComboboxItem>
        )}
      </ComboboxList>
    </Combobox.Root>
  );
}
