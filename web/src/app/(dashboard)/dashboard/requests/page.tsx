"use client";

import * as React from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, EllipsisVertical, Inbox, Pencil, Trash2, TriangleAlert, X } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { DashboardHeader } from "@/components/dashboard-header";
import { StatusPill } from "@/components/ui/status-pill";
import { MetaPill, TypePill } from "@/components/ui/type-pill";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DataList,
  DataListEmpty,
  DataListRefreshError,
  readListPagination,
} from "@/components/data-list";
import type { MobileAction } from "@/components/data-list";
import type {
  BulkAction,
  ColumnDef,
  FacetDef,
  GroupByDef,
  SortOption,
} from "@/components/data-list";
import { useUser } from "@/components/providers/user-provider";
import { EditRequestDialog } from "@/components/request-media-dialog";
import { apiFetchResponse } from "@/lib/api/fetch";
import * as requestsApi from "@/lib/api/gen/endpoints/requests/requests";
import type { MediaRequest } from "@/lib/api/gen/models";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { bulkMutate } from "@/lib/bulk-mutate";
import { requestQualityLabel, seasonsLabel } from "@/lib/request-form";

const ACTION_DONE = { approve: "approved", reject: "rejected", delete: "deleted" } as const;
type RequestAction = keyof typeof ACTION_DONE;

function callRequestAction(id: string, action: RequestAction): Promise<unknown> {
  if (action === "approve") return requestsApi.approveRequest(id);
  if (action === "reject") return requestsApi.rejectRequest(id);
  return requestsApi.deleteRequest(id);
}

function capitalize(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

const STATUS_ORDER: Record<string, number> = {
  pending: 0,
  approved: 1,
  downloading: 2,
  downloaded: 3,
  rejected: 4,
};

const REQUEST_PAGE_SIZE = 100;

/** The quality and the note have no effect after the download starts. */
function canEdit(request: MediaRequest): boolean {
  return request.status === "pending" || request.status === "approved";
}

const STATUS_FILTERS = [
  { value: "all", label: "All statuses" },
  { value: "pending", label: "Pending" },
  { value: "approved", label: "Approved" },
  { value: "downloading", label: "Downloading" },
  { value: "downloaded", label: "Downloaded" },
  { value: "rejected", label: "Rejected" },
] as const;

const TYPE_FILTERS = [
  { value: "all", label: "All types" },
  { value: "movie", label: "Movie" },
  { value: "show", label: "Show" },
] as const;

// DataList pages on the server when `onPaginationChange` is set; the URL owns the page.
const URL_OWNS_PAGE = () => {};

function knownFilter<const T extends readonly { value: string }[]>(
  options: T,
  value: string | null,
): T[number]["value"] {
  return options.some((option) => option.value === value) ? value! : "all";
}

function parseTotalCount(raw: string | null): number | null {
  if (raw == null || raw.trim() === "") return null;
  const parsed = Number(raw);
  if (!Number.isInteger(parsed) || parsed < 0) return null;
  return parsed;
}

function DatasetFilter({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: readonly { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger aria-label={label}>
        <SelectValue>{options.find((option) => option.value === value)?.label}</SelectValue>
      </SelectTrigger>
      <SelectContent>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export default function RequestsPage() {
  const { user } = useUser();
  const qc = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const statusFilter = knownFilter(STATUS_FILTERS, searchParams.get("status"));
  const typeFilter = knownFilter(TYPE_FILTERS, searchParams.get("type"));
  const search = (searchParams.get("q") ?? "").trim();
  const listPage = readListPagination(searchParams, { defaultPageSize: REQUEST_PAGE_SIZE });
  const [editing, setEditing] = React.useState<MediaRequest | null>(null);

  const setDatasetFilter = (kind: "status" | "type", value: string) => {
    const params = new URLSearchParams(searchParams);
    if (value === "all") params.delete(kind);
    else params.set(kind, value);
    params.delete("p");
    router.replace(params.size ? `${pathname}?${params}` : pathname, { scroll: false });
  };

  const requestsQuery = useQuery({
    queryKey: [
      "requests",
      "list",
      listPage.page,
      listPage.pageSize,
      statusFilter,
      typeFilter,
      search,
    ],
    queryFn: async ({ signal }) => {
      // The page total is in a header, so read the full response.
      const url = requestsApi.getListRequestsUrl({
        limit: listPage.pageSize,
        offset: (listPage.page - 1) * listPage.pageSize,
        ...(statusFilter === "all" ? {} : { status: statusFilter }),
        ...(typeFilter === "all" ? {} : { media_type: typeFilter }),
        ...(search ? { q: search } : {}),
      });
      const { data, headers } = await apiFetchResponse<MediaRequest[]>(url, {
        method: "GET",
        signal,
      });
      return { items: data, total: parseTotalCount(headers.get("x-total-count")) };
    },
  });

  const requests = requestsQuery.data?.items ?? [];
  const totalCount = requestsQuery.data?.total ?? undefined;
  const loadError = requestsQuery.isError && !requestsQuery.data ? "Failed to load requests" : null;
  const datasetFiltered = statusFilter !== "all" || typeFilter !== "all" || search !== "";

  async function runRequestAction(id: string, action: RequestAction) {
    try {
      await callRequestAction(id, action);
    } catch (error) {
      toast.error(apiErrorDetail(error, `Failed to ${action} request`));
      return;
    }
    toast.success(`Request ${ACTION_DONE[action]}`);
    await qc.invalidateQueries({ queryKey: ["requests"] });
  }

  const bulkRun = React.useCallback(
    async (items: MediaRequest[], action: RequestAction) => {
      const ids = items.map((r) => r.id);
      if (!ids.length) return;
      const verbLabel = ACTION_DONE[action];
      // Cap concurrency so "select all" doesn't flood the backend with
      // hundreds of in-flight mutations.
      const { ok, failed } = await bulkMutate(ids, async (id) => {
        await callRequestAction(id, action);
      });
      if (ok > 0) {
        toast.success(`${ok} request${ok !== 1 ? "s" : ""} ${verbLabel}`);
      }
      if (failed > 0) {
        toast.error(`${failed} request(s) could not be ${verbLabel}`);
      }
      await qc.invalidateQueries({ queryKey: ["requests"] });
    },
    [qc],
  );

  const columns = React.useMemo<ColumnDef<MediaRequest>[]>(
    () => [
      {
        id: "title",
        header: "Title",
        width: "minmax(0,1fr)",
        mobile: { role: "title" },
        render: (r) => (
          <span className="truncate text-sm font-medium">
            {r.title}
            {r.season_numbers?.length ? (
              <span className="ml-2 text-xs font-normal text-muted-foreground">
                {seasonsLabel(r.season_numbers)}
              </span>
            ) : null}
          </span>
        ),
      },
      {
        id: "type",
        header: "Type",
        width: "72px",
        mobile: { role: "meta", order: 1 },
        render: (r) => <TypePill>{r.media_type === "show" ? "Show" : "Movie"}</TypePill>,
      },
      {
        id: "quality",
        header: "Quality",
        width: "88px",
        hideBelow: "sm",
        mobile: { role: "meta", order: 2 },
        render: (r) => (
          <MetaPill className="font-mono">{requestQualityLabel(r.wanted_quality)}</MetaPill>
        ),
      },
      {
        id: "requested_by",
        header: "Requested by",
        width: "160px",
        hideBelow: "lg",
        mobile: {
          role: "subtitle",
          render: (r) => (
            <span className="truncate">
              Requested by {r.requested_by_username ?? "—"}
              {r.note ? ` · “${r.note}”` : ""}
            </span>
          ),
        },
        render: (r) => (
          <span
            className="truncate text-xs text-muted-foreground"
            title={r.requested_by_username ?? undefined}
          >
            {r.requested_by_username ?? "—"}
          </span>
        ),
      },
      {
        id: "created",
        header: "Created",
        width: "100px",
        hideBelow: "md",
        mono: true,
        mobile: { role: "meta", order: 3 },
        render: (r) => (
          <span className="text-xs text-muted-foreground">
            {r.created_at ? new Date(r.created_at).toLocaleDateString() : "—"}
          </span>
        ),
      },
      {
        id: "note",
        header: "Note",
        width: "200px",
        hideBelow: "lg",
        mobile: { role: "hidden" },
        render: (r) =>
          r.note ? (
            <span className="block truncate pr-4 text-xs text-muted-foreground" title={r.note}>
              {r.note}
            </span>
          ) : null,
      },
      {
        id: "status",
        header: "Status",
        width: "112px",
        mobile: { role: "status" },
        render: (r) => <StatusPill status={r.status} />,
      },
    ],
    [],
  );

  const facets = React.useMemo<FacetDef<MediaRequest>[]>(
    () => [
      {
        id: "quality",
        label: "Quality (this page)",
        options: [
          { value: "4K", label: "4K" },
          { value: "1080p", label: "1080p" },
          { value: "720p", label: "720p" },
          { value: "SD", label: "SD" },
          { value: "Default", label: "Default" },
        ],
        predicate: (r, values, op) => {
          const hit = values.includes(requestQualityLabel(r.wanted_quality));
          return op === "excludes" ? !hit : hit;
        },
      },
    ],
    [],
  );

  const sortOptions = React.useMemo<SortOption<MediaRequest>[]>(
    () => [
      {
        id: "newest",
        label: "Newest on this page",
        compare: (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
      },
      {
        id: "oldest",
        label: "Oldest on this page",
        compare: (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
      },
      {
        id: "title-asc",
        label: "Title A–Z on this page",
        compare: (a, b) => a.title.localeCompare(b.title),
      },
      {
        id: "title-desc",
        label: "Title Z–A on this page",
        compare: (a, b) => b.title.localeCompare(a.title),
      },
    ],
    [],
  );

  const groupings = React.useMemo<GroupByDef<MediaRequest>[]>(
    () => [
      {
        id: "status",
        label: "Status (this page)",
        getGroup: (r) => ({
          key: r.status,
          label: capitalize(r.status),
          sortOrder: STATUS_ORDER[r.status] ?? 99,
        }),
      },
      {
        id: "type",
        label: "Type (this page)",
        getGroup: (r) => ({
          key: r.media_type,
          label: r.media_type === "show" ? "Shows" : "Movies",
        }),
      },
    ],
    [],
  );

  const deleteAction = React.useMemo<BulkAction<MediaRequest>>(
    () => ({
      id: "delete",
      label: "Delete",
      icon: <Trash2 className="h-3.5 w-3.5" />,
      variant: "destructive",
      onRun: (items) => bulkRun(items, "delete"),
    }),
    [bulkRun],
  );

  const bulkActions = React.useMemo<BulkAction<MediaRequest>[]>(
    () =>
      user?.is_superuser
        ? [
            {
              id: "approve",
              label: "Approve",
              icon: <Check className="h-3.5 w-3.5" />,
              variant: "secondary",
              onRun: (items) =>
                bulkRun(
                  items.filter((r) => r.status === "pending"),
                  "approve",
                ),
            },
            {
              id: "reject",
              label: "Reject",
              icon: <X className="h-3.5 w-3.5" />,
              variant: "secondary",
              onRun: (items) =>
                bulkRun(
                  items.filter((r) => r.status === "pending"),
                  "reject",
                ),
            },
            deleteAction,
          ]
        : [deleteAction],
    [user?.is_superuser, bulkRun, deleteAction],
  );

  const mobileActions = React.useCallback(
    (r: MediaRequest): MobileAction[] => {
      const out: MobileAction[] = [];
      if (user?.is_superuser && r.status === "pending") {
        out.push(
          {
            id: "approve",
            label: "Approve",
            icon: <Check />,
            onSelect: () => void runRequestAction(r.id, "approve"),
          },
          {
            id: "reject",
            label: "Reject",
            icon: <X />,
            onSelect: () => void runRequestAction(r.id, "reject"),
          },
        );
      }
      if (canEdit(r)) {
        out.push({
          id: "edit",
          label: "Edit",
          icon: <Pencil />,
          onSelect: () => setEditing(r),
        });
      }
      out.push({
        id: "delete",
        label: "Delete",
        icon: <Trash2 />,
        destructive: true,
        onSelect: () => void runRequestAction(r.id, "delete"),
      });
      return out;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user?.is_superuser],
  );

  const renderRowActions = React.useCallback(
    (r: MediaRequest) => (
      <>
        {user?.is_superuser && r.status === "pending" && (
          <>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground hover:text-success"
              title="Approve"
              onClick={() => void runRequestAction(r.id, "approve")}
            >
              <Check className="h-3.5 w-3.5" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="h-7 w-7 text-muted-foreground hover:text-destructive"
              title="Reject"
              onClick={() => void runRequestAction(r.id, "reject")}
            >
              <X className="h-3.5 w-3.5" />
            </Button>
          </>
        )}
        <DropdownMenu>
          <DropdownMenuTrigger
            render={
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 text-muted-foreground"
                aria-label={`Actions for ${r.title}`}
              >
                <EllipsisVertical className="h-4 w-4" />
              </Button>
            }
          />
          <DropdownMenuContent align="end">
            {canEdit(r) && (
              <DropdownMenuItem onClick={() => setEditing(r)}>
                <Pencil className="mr-2 h-4 w-4" />
                Edit
              </DropdownMenuItem>
            )}
            <DropdownMenuItem
              className="text-destructive"
              onClick={() => void runRequestAction(r.id, "delete")}
            >
              <Trash2 className="mr-2 h-4 w-4" />
              Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </>
    ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [user?.is_superuser],
  );

  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Requests" }]}
      />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">
        {requestsQuery.isError && requestsQuery.data && (
          <DataListRefreshError
            title="Failed to refresh requests"
            onRetry={() => void requestsQuery.refetch()}
          />
        )}
        {loadError ? (
          <DataListEmpty
            icon={<TriangleAlert />}
            title={loadError}
            description="Check that the backend is reachable, then retry."
            action={
              <Button variant="outline" size="sm" onClick={() => void requestsQuery.refetch()}>
                Retry
              </Button>
            }
          />
        ) : (
          <DataList<MediaRequest>
            savedViews="requests"
            key={`${statusFilter}:${typeFilter}`}
            data={requests}
            getId={(r) => r.id}
            columns={columns}
            searchPlaceholder="Search titles…"
            searchMaxLength={200}
            selectionResetKey={search}
            facets={facets}
            sortOptions={sortOptions}
            defaultSort="newest"
            groupings={groupings}
            defaultGroupId="status"
            collapseStorageKey="requests"
            bulkActions={bulkActions}
            pageSize={listPage.pageSize}
            pageSizeOptions={[20, 50, 100, 200]}
            totalCount={totalCount}
            onPaginationChange={URL_OWNS_PAGE}
            toolbarLeading={
              <div className="flex items-center gap-2">
                <DatasetFilter
                  label="Status for the full list"
                  value={statusFilter}
                  options={STATUS_FILTERS}
                  onChange={(value) => setDatasetFilter("status", value)}
                />
                <DatasetFilter
                  label="Type for the full list"
                  value={typeFilter}
                  options={TYPE_FILTERS}
                  onChange={(value) => setDatasetFilter("type", value)}
                />
              </div>
            }
            loading={requestsQuery.isLoading}
            emptyIcon={<Inbox />}
            emptyTitle={datasetFiltered ? "No matching requests" : "No requests yet"}
            emptyDescription={
              datasetFiltered
                ? "No requests match this search, status, and type."
                : "Requests will appear here when users submit them."
            }
            rowActions={renderRowActions}
            mobileActions={mobileActions}
            mobileActionsTitle={(r) => r.title}
          />
        )}
      </main>
      {editing ? (
        <EditRequestDialog key={editing.id} request={editing} onClose={() => setEditing(null)} />
      ) : null}
    </>
  );
}
