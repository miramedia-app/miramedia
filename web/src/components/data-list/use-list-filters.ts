"use client";

import * as React from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { ActiveFilter, FilterOperator } from "./types";

const OP_PREFIX: Record<FilterOperator, string> = {
  is: "",
  is_not: "!",
  includes: "",
  excludes: "!",
};

function decodeFilterToken(token: string): string {
  try {
    return decodeURIComponent(token.trim());
  } catch {
    return "";
  }
}

export function parseFilterParam(raw: string | null): ActiveFilter[] {
  if (!raw) return [];
  return raw
    .split("&")
    .map((segment) => segment.trim())
    .filter(Boolean)
    .map((segment) => {
      const [rawKey, rawValues = ""] = segment.split(":");
      if (!rawKey) return null;
      const negated = rawKey.startsWith("!");
      const facetId = negated ? rawKey.slice(1) : rawKey;
      const values = rawValues.split(",").map(decodeFilterToken).filter(Boolean);
      if (values.length === 0) return null;
      const operator: FilterOperator = negated ? "excludes" : "includes";
      return { facetId, operator, values } as ActiveFilter;
    })
    .filter((f): f is ActiveFilter => f != null);
}

export function serializeFilters(filters: ActiveFilter[]): string {
  return filters
    .filter((f) => f.values.length > 0)
    .map(
      (f) =>
        `${OP_PREFIX[f.operator]}${f.facetId}:${f.values
          .map((v) => encodeURIComponent(v))
          .join(",")}`,
    )
    .join("&");
}

export interface UseListFiltersOptions {
  /** Sync to URL search params. Defaults to true. */
  urlSync?: boolean;
  /** Param name for filters (default 'f'). */
  filterParam?: string;
  /** Param name for free-text search (default 'q'). */
  searchParam?: string;
  /** Param name for sort (default 's'). */
  sortParam?: string;
  /** Param name for group-by (default 'g'). */
  groupParam?: string;
  /** Param name for page (default 'p'). */
  pageParam?: string;
  /** Param name for page-size (default 'ps'). */
  pageSizeParam?: string;
  /** Default search value. */
  defaultSearch?: string;
  /** Default sort id. */
  defaultSort?: string;
  /** Default group-by id. */
  defaultGroup?: string;
  /** Default page size (default 50). */
  defaultPageSize?: number;
  /** Largest page size the list offers (default `MAX_PAGE_SIZE`); a larger `ps` in the URL reads as this. */
  maxPageSize?: number;
}

export interface ListFiltersState {
  filters: ActiveFilter[];
  setFilters: (next: ActiveFilter[] | ((prev: ActiveFilter[]) => ActiveFilter[])) => void;
  search: string;
  setSearch: (next: string) => void;
  sort: string;
  setSort: (next: string) => void;
  group: string;
  setGroup: (next: string) => void;
  page: number;
  setPage: (next: number) => void;
  pageSize: number;
  setPageSize: (next: number) => void;
  clearAll: () => void;
  /** The filters, search, sort and group as URL parameters, without the page. */
  viewQuery: string;
  /** Show the list as a `viewQuery` tells, from page 1. An empty text gives the defaults. */
  applyView: (query: string) => void;
  /**
   * Href for this page with the list's intended params (including an own
   * navigation still in flight), changed by `mutate`. Build every in-page
   * navigation with it so a newer navigation carries the list state.
   */
  buildHref: (mutate: (params: URLSearchParams) => void) => string;
}

type ListParamConfig = Required<Omit<UseListFiltersOptions, "urlSync">>;

interface ListValues {
  filters: ActiveFilter[];
  search: string;
  sort: string;
  group: string;
  page: number;
  pageSize: number;
}

/** A filter, search, sort or group change starts again at page 1. */
function withPageReset(prev: ListValues, next: ListValues): ListValues {
  const scopeChanged =
    serializeFilters(prev.filters) !== serializeFilters(next.filters) ||
    // Whitespace at the ends does not change what a search matches.
    prev.search.trim() !== next.search.trim() ||
    prev.sort !== next.sort ||
    prev.group !== next.group;
  return scopeChanged ? { ...next, page: 1 } : next;
}

/** DataList's page-size choices when a list does not pass its own. */
export const DEFAULT_PAGE_SIZE_OPTIONS = [20, 50, 100, 200];
/** The largest default page size; list endpoints cap `limit` at the same value. */
export const MAX_PAGE_SIZE = Math.max(...DEFAULT_PAGE_SIZE_OPTIONS);

export type ListPaginationOptions = Partial<
  Pick<ListParamConfig, "pageParam" | "pageSizeParam" | "defaultPageSize" | "maxPageSize">
>;

/**
 * Page and page size from URL params, as the list shows them. Server-paged
 * pages build their request from this, so the request and the footer agree.
 */
export function readListPagination(
  params: { get(name: string): string | null },
  {
    pageParam = "p",
    pageSizeParam = "ps",
    defaultPageSize = 50,
    maxPageSize = MAX_PAGE_SIZE,
  }: ListPaginationOptions = {},
): { page: number; pageSize: number } {
  const pageRaw = params.get(pageParam);
  const psRaw = params.get(pageSizeParam);
  return {
    page: pageRaw ? Math.max(1, Number.parseInt(pageRaw, 10) || 1) : 1,
    pageSize: psRaw
      ? Math.min(maxPageSize, Math.max(1, Number.parseInt(psRaw, 10) || defaultPageSize))
      : defaultPageSize,
  };
}

function readList(params: URLSearchParams, c: ListParamConfig): ListValues {
  return {
    filters: parseFilterParam(params.get(c.filterParam)),
    search: params.get(c.searchParam) ?? c.defaultSearch,
    sort: params.get(c.sortParam) ?? c.defaultSort,
    group: params.get(c.groupParam) ?? c.defaultGroup,
    ...readListPagination(params, c),
  };
}

function writeList(params: URLSearchParams, values: ListValues, c: ListParamConfig) {
  const fStr = serializeFilters(values.filters);
  if (fStr) params.set(c.filterParam, fStr);
  else params.delete(c.filterParam);
  // An empty value that differs from its default is written as `s=` / `g=`
  // so an explicit "none" survives the round trip.
  if (values.search !== c.defaultSearch) params.set(c.searchParam, values.search);
  else params.delete(c.searchParam);
  if (values.sort !== c.defaultSort) params.set(c.sortParam, values.sort);
  else params.delete(c.sortParam);
  if (values.group !== c.defaultGroup) params.set(c.groupParam, values.group);
  else params.delete(c.groupParam);
  if (values.page > 1) params.set(c.pageParam, String(values.page));
  else params.delete(c.pageParam);
  if (values.pageSize !== c.defaultPageSize) params.set(c.pageSizeParam, String(values.pageSize));
  else params.delete(c.pageSizeParam);
}

/** The list subset of `params`, normalized through the write rules. */
function listKey(params: string, c: ListParamConfig): string {
  const normalized = new URLSearchParams();
  writeList(normalized, readList(new URLSearchParams(params), c), c);
  return normalized.toString();
}

/**
 * List state (filters, search, sort, group, page, page size). With `urlSync`
 * the URL is the only committed state. An edit navigates with
 * `router.replace` inside a Transition and shows at once through
 * `useOptimistic`; React drops the optimistic value when that navigation
 * commits or a newer one supersedes it. Search text alone keeps a local
 * draft until its debounce commits it.
 */
export function useListFilters(opts: UseListFiltersOptions = {}): ListFiltersState {
  const urlSync = opts.urlSync ?? true;
  const config: ListParamConfig = {
    filterParam: opts.filterParam ?? "f",
    searchParam: opts.searchParam ?? "q",
    sortParam: opts.sortParam ?? "s",
    groupParam: opts.groupParam ?? "g",
    pageParam: opts.pageParam ?? "p",
    pageSizeParam: opts.pageSizeParam ?? "ps",
    defaultSearch: opts.defaultSearch ?? "",
    defaultSort: opts.defaultSort ?? "",
    defaultGroup: opts.defaultGroup ?? "",
    defaultPageSize: opts.defaultPageSize ?? 50,
    maxPageSize: opts.maxPageSize ?? MAX_PAGE_SIZE,
  };

  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [localParams, setLocalParams] = React.useState("");
  const committed = urlSync ? searchParams.toString() : localParams;
  const [optimistic, showOptimistic] = React.useOptimistic(
    committed,
    (current: string, next: ListValues) => {
      const params = new URLSearchParams(current);
      writeList(params, next, config);
      return params.toString();
    },
  );
  const shownParams = new URLSearchParams(optimistic);
  // Keep one filters array per filter value, so consumers that defer work on
  // it (DataList's filtering) do not redo it for every keystroke.
  const filterRaw = shownParams.get(config.filterParam);
  const filters = React.useMemo(() => parseFilterParam(filterRaw), [filterRaw]);
  const shown = { ...readList(shownParams, config), filters };

  const [searchDraft, setSearchDraft] = React.useState<string | null>(null);
  const values =
    searchDraft === null ? shown : withPageReset(shown, { ...shown, search: searchDraft });

  // A committed list change that differs from what was on screen is not this
  // list's own navigation (Back/Forward, a link): it cancels the typed draft.
  const committedKey = listKey(committed, config);
  const shownKey = listKey(optimistic, config);
  const [previous, setPrevious] = React.useState({ committed: committedKey, shown: shownKey });
  if (previous.committed !== committedKey || previous.shown !== shownKey) {
    setPrevious({ committed: committedKey, shown: shownKey });
    const external = previous.committed !== committedKey && committedKey !== previous.shown;
    if (external && searchDraft !== null) setSearchDraft(null);
  }

  // Back/Forward is never this list's own write, whatever URL it lands on:
  // drop the typed draft (and with it the pending debounce).
  React.useEffect(() => {
    if (!urlSync) return;
    const onHistory = () => setSearchDraft(null);
    window.addEventListener("popstate", onHistory);
    return () => window.removeEventListener("popstate", onHistory);
  }, [urlSync]);

  // Insertion effects run before every layout and passive effect of the
  // commit, so setters called from child effects (DataList's clamp) see the
  // values of this render.
  const latest = React.useRef({ optimistic, values, config });
  React.useInsertionEffect(() => {
    latest.current = { optimistic, values, config };
  });

  const commit = React.useCallback(
    (change: (prev: ListValues) => ListValues) => {
      const prev = latest.current;
      const next = change(prev.values);
      const params = new URLSearchParams(prev.optimistic);
      writeList(params, next, prev.config);
      const qs = params.toString();
      latest.current = { ...prev, optimistic: qs, values: next };
      setSearchDraft(null);
      if (qs === prev.optimistic) return;
      if (!urlSync) {
        setLocalParams(qs);
        return;
      }
      React.startTransition(() => {
        showOptimistic(next);
        router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
      });
    },
    [urlSync, router, pathname, showOptimistic],
  );

  // The typed text is part of the latest values at once, so a commit in the
  // same tick (Clear calls setSearch then setFilters) carries it.
  const setSearch = React.useCallback((search: string) => {
    const prev = latest.current;
    latest.current = {
      ...prev,
      values: withPageReset(prev.values, { ...prev.values, search }),
    };
    setSearchDraft(search);
  }, []);

  // Debounce search so each keystroke doesn't navigate. 200ms is below
  // user-perceived lag and coalesces bursts.
  React.useEffect(() => {
    if (searchDraft === null) return;
    const handle = setTimeout(() => commit((prev) => prev), 200);
    return () => clearTimeout(handle);
  }, [searchDraft, commit]);

  const setFilters = React.useCallback(
    (next: ActiveFilter[] | ((prev: ActiveFilter[]) => ActiveFilter[])) =>
      commit((prev) =>
        withPageReset(prev, {
          ...prev,
          filters: typeof next === "function" ? next(prev.filters) : next,
        }),
      ),
    [commit],
  );
  const setSort = React.useCallback(
    (sort: string) => commit((prev) => withPageReset(prev, { ...prev, sort })),
    [commit],
  );
  const setGroup = React.useCallback(
    (group: string) => commit((prev) => withPageReset(prev, { ...prev, group })),
    [commit],
  );
  const setPage = React.useCallback(
    (page: number) => commit((prev) => ({ ...prev, page })),
    [commit],
  );
  const setPageSize = React.useCallback(
    (pageSize: number) => commit((prev) => ({ ...prev, pageSize })),
    [commit],
  );
  const clearAll = React.useCallback(
    () =>
      commit((prev) =>
        withPageReset(prev, {
          ...prev,
          filters: [],
          search: latest.current.config.defaultSearch,
        }),
      ),
    [commit],
  );
  const applyView = React.useCallback(
    (query: string) =>
      commit((prev) => ({
        ...readList(new URLSearchParams(query), latest.current.config),
        page: 1,
        pageSize: prev.pageSize,
      })),
    [commit],
  );
  const viewParams = new URLSearchParams();
  writeList(viewParams, { ...values, page: 1, pageSize: config.defaultPageSize }, config);
  const viewQuery = viewParams.toString();
  const buildHref = React.useCallback(
    (mutate: (params: URLSearchParams) => void) => {
      const params = new URLSearchParams(optimistic);
      mutate(params);
      const qs = params.toString();
      return qs ? `${pathname}?${qs}` : pathname;
    },
    [optimistic, pathname],
  );

  return {
    filters: values.filters,
    setFilters,
    search: values.search,
    setSearch,
    sort: values.sort,
    setSort,
    group: values.group,
    setGroup,
    page: values.page,
    setPage,
    pageSize: values.pageSize,
    setPageSize,
    clearAll,
    viewQuery,
    applyView,
    buildHref,
  };
}
