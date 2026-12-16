import { parseFilterParam } from "@/components/data-list/use-list-filters";
import type { EncodeJobList, EncodeJobRead } from "@/lib/api/gen/models";

export type EncodeJob = EncodeJobRead;
type EncodeGroup = "active" | "history";
export type EncodeQueueTab = "all" | EncodeGroup;

/** Server group for the `group` facet in the list URL. Zero or both groups mean all jobs. */
export function encodeTabFromFilter(filterParam: string | null): EncodeQueueTab {
  const filter = parseFilterParam(filterParam).find((f) => f.facetId === "group");
  const groups = new Set(filter?.values.filter((v) => v === "active" || v === "history"));
  if (groups.size !== 1) return "all";
  const [only] = groups as Set<EncodeGroup>;
  if (filter?.operator === "excludes") return only === "active" ? "history" : "active";
  return only!;
}

/** One server page for All, Active or History. The server applies the status group. */
export async function loadEncodePage(
  tab: EncodeQueueTab,
  offset: number,
  limit: number,
  fetchPage: (query: {
    group?: EncodeGroup;
    offset: number;
    limit: number;
  }) => Promise<EncodeJobList>,
): Promise<EncodeJobList> {
  return fetchPage(tab === "all" ? { offset, limit } : { group: tab, offset, limit });
}
