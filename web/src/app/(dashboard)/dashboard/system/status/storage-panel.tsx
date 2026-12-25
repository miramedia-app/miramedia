"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { HardDrive, LoaderCircle, SearchCheck } from "lucide-react";
import { toast } from "sonner";

import { confirmAction } from "@/components/confirm-dialog";
import { DataList, useListFilters } from "@/components/data-list";
import type { ColumnDef, FacetDef } from "@/components/data-list";
import { StatCard } from "@/components/stats/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Progress, ProgressLabel } from "@/components/ui/progress";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { StatusPill } from "@/components/ui/status-pill";
import { TypePill, MetaPill } from "@/components/ui/type-pill";
import {
  checkDiagnosticsStorage,
  getDiagnosticsStorage,
  getDiagnosticsStorageFile,
  listDiagnosticsStorageFiles,
  repairDiagnosticsStorageFile,
} from "@/lib/api/gen/endpoints/diagnostics/diagnostics";
import type {
  PaginatedStorageHealthFiles as StorageHealthFilesPage,
  StorageHealthFile,
  StorageHealthSummary,
} from "@/lib/api/gen/models";
import {
  STORAGE_HEALTH_COPY,
  STORAGE_HEALTH_ERROR_MESSAGE,
  STORAGE_REPAIRS,
  STORAGE_SEARCH_INVALID_MESSAGE,
  formatBytes,
  parseStorageHealthSearch,
  storageHealthAllClear,
  storageHealthFilterParam,
  storageHealthImportsHref,
  storageHealthTitleHref,
  storageHealthUnknownHint,
  storageHealthViewState,
  STORAGE_PAGE_SIZE_MAX,
  storagePageSizeOverflow,
  storageSearchQueryProblem,
  volumeUsedPercent,
  type StorageHealthListParams,
  type StorageHealthSqlState,
  type StorageRepair,
} from "@/lib/status";
import { ApiError } from "@/lib/api/fetch";
import { qk } from "@/lib/query-keys";
import { qualityToString } from "@/lib/utils";

const STATE_LABELS: Record<StorageHealthFile["state"], string> = {
  corrupt: "Corrupt",
  unknown: "Not hashed",
  orphaned: "Orphaned",
  pending: "Pending",
  healthy: "Healthy",
  missing: "Missing",
  inaccessible: "Inaccessible",
};

type StorageListParams = Pick<
  StorageHealthListParams,
  "offset" | "limit" | "state" | "mediaType" | "q"
>;

// DataList pages on the server when `onPaginationChange` is set; the URL owns the page.
const URL_OWNS_PAGE = () => {};

// Pages of one search/filter/page-size differ only by offset.
function sameListFamily(
  a: Parameters<typeof qk.diagnostics.storage.list>[0],
  b: StorageListParams,
): boolean {
  return a.limit === b.limit && a.state === b.state && a.mediaType === b.mediaType && a.q === b.q;
}

export function StatusStoragePanel() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const parsed = parseStorageHealthSearch(searchParams);
  const list = useListFilters({ defaultPageSize: 50, maxPageSize: STORAGE_PAGE_SIZE_MAX });
  const { buildHref } = list;
  const listParams: StorageListParams = {
    offset: parsed.offset,
    limit: parsed.limit,
    state: parsed.state,
    mediaType: parsed.mediaType,
    q: parsed.q,
  };
  const searchProblem = storageSearchQueryProblem(parsed.q);

  const queryClient = useQueryClient();
  // The end time of the last check when the user started a new one.
  const [checkStart, setCheckStart] = React.useState<{ last: string | null } | null>(null);
  const summaryQuery = useQuery({
    queryKey: qk.diagnostics.storage.summary(),
    queryFn: ({ signal }): Promise<StorageHealthSummary> => getDiagnosticsStorage({ signal }),
    refetchInterval: checkStart ? 5000 : false,
  });
  const checkedAt = summaryQuery.data?.missing_checked_at ?? null;
  const [repairing, setRepairing] = React.useState(false);

  React.useEffect(() => {
    if (!checkStart || checkedAt === checkStart.last) return;
    setCheckStart(null);
    toast.success("The check for missing files is done");
    void queryClient.invalidateQueries({ queryKey: qk.diagnostics.storage.summary() });
  }, [checkStart, checkedAt, queryClient]);

  const startCheck = async () => {
    setCheckStart({ last: checkedAt });
    try {
      await checkDiagnosticsStorage();
    } catch {
      setCheckStart(null);
      toast.error("Could not start the check");
    }
  };

  const repair = async (file: StorageHealthFile, step: StorageRepair) => {
    const { title, description, label } = step;
    if (!(await confirmAction({ title, description, confirmLabel: label }))) return;
    setRepairing(true);
    try {
      await repairDiagnosticsStorageFile(file.media_type, file.file_id, { action: step.action });
      toast.success(step.done);
      if (step.action === "remove_record") closeDetail();
    } catch (error) {
      toast.error(
        error instanceof ApiError && typeof error.detail === "string"
          ? error.detail
          : "The repair failed",
      );
    } finally {
      setRepairing(false);
      void queryClient.invalidateQueries({ queryKey: qk.diagnostics.storage.summary() });
    }
  };

  const listQuery = useQuery({
    queryKey: qk.diagnostics.storage.list(listParams),
    enabled: searchProblem === null,
    placeholderData: (previous: StorageHealthFilesPage | undefined, previousQuery) =>
      previousQuery && sameListFamily(previousQuery.queryKey[3], listParams) ? previous : undefined,
    queryFn: async ({ signal }): Promise<StorageHealthFilesPage> => {
      return listDiagnosticsStorageFiles(
        {
          offset: listParams.offset,
          limit: listParams.limit,
          ...(listParams.state ? { state: listParams.state } : {}),
          ...(listParams.mediaType ? { media_type: listParams.mediaType } : {}),
          ...(listParams.q ? { q: listParams.q } : {}),
        },
        { signal },
      );
    },
  });

  const detailQuery = useQuery({
    queryKey: qk.diagnostics.storage.detail(
      parsed.detailMediaType ?? "",
      parsed.detailFileId ?? "",
    ),
    enabled: Boolean(parsed.detailMediaType && parsed.detailFileId),
    queryFn: async ({ signal }) => {
      return getDiagnosticsStorageFile(parsed.detailMediaType!, parsed.detailFileId!, { signal });
    },
  });

  const replaceParams = React.useCallback(
    (mutate: (next: URLSearchParams) => void) => router.replace(buildHref(mutate)),
    [buildHref, router],
  );

  const pageSizeOverflow = storagePageSizeOverflow(searchParams);
  React.useEffect(() => {
    if (pageSizeOverflow) replaceParams((next) => next.set("ps", String(parsed.limit)));
  }, [pageSizeOverflow, parsed.limit, replaceParams]);

  const filterHref = React.useCallback(
    (state: StorageHealthSqlState) =>
      buildHref((next) => {
        const f = storageHealthFilterParam({
          state,
          mediaType: parseStorageHealthSearch(next).mediaType,
        });
        if (f) next.set("f", f);
        else next.delete("f");
        next.delete("p");
      }),
    [buildHref],
  );

  const openDetail = React.useCallback(
    (item: StorageHealthFile) => {
      replaceParams((next) => {
        next.set("mt", item.media_type);
        next.set("fid", item.file_id);
      });
    },
    [replaceParams],
  );

  const closeDetail = React.useCallback(() => {
    replaceParams((next) => {
      next.delete("mt");
      next.delete("fid");
    });
  }, [replaceParams]);

  const columns = React.useMemo<ColumnDef<StorageHealthFile>[]>(
    () => [
      {
        id: "title",
        header: "Title",
        width: "minmax(0,1fr)",
        mobile: { role: "title" },
        render: (row) => (
          <span className="truncate text-sm font-medium">
            {row.media_title || "Untitled"}
            {row.episode ? ` ${row.episode}` : ""}
          </span>
        ),
      },
      {
        id: "type",
        header: "Type",
        width: "72px",
        mobile: { role: "meta", order: 1 },
        render: (row) => <TypePill>{row.media_type === "show" ? "Show" : "Movie"}</TypePill>,
      },
      {
        id: "state",
        header: "State",
        width: "110px",
        mobile: { role: "meta", order: 0 },
        render: (row) => <StatusPill status={row.state} label={STATE_LABELS[row.state]} />,
      },
      {
        id: "quality",
        header: "Quality",
        width: "88px",
        hideBelow: "md",
        mobile: { role: "meta", order: 2 },
        render: (row) => <MetaPill>{qualityToString(row.quality)}</MetaPill>,
      },
    ],
    [],
  );

  const facets = React.useMemo<FacetDef<StorageHealthFile>[]>(
    () => [
      {
        id: "state",
        label: "State",
        options: [
          { value: "missing", label: "Missing" },
          { value: "corrupt", label: "Corrupt" },
          { value: "unknown", label: "Not hashed" },
          { value: "orphaned", label: "Orphaned" },
          { value: "pending", label: "Pending" },
          { value: "healthy", label: "Healthy" },
        ],
        defaultOperator: "is",
        operators: ["is"],
        predicate: (_item, _values, _operator) => true,
      },
      {
        id: "media_type",
        label: "Type",
        options: [
          { value: "show", label: "Show" },
          { value: "movie", label: "Movie" },
        ],
        defaultOperator: "is",
        operators: ["is"],
        predicate: (_item, _values, _operator) => true,
      },
    ],
    [],
  );

  const countsView = storageHealthViewState({
    isPending: summaryQuery.isPending,
    isError: summaryQuery.isError,
    data: summaryQuery.data?.counts ?? null,
  });
  const hasData = listQuery.data !== undefined;
  // Without cached rows the error replaces the list body; with cached rows it
  // sits above them. A retry with no data shows the skeleton, never "No matches".
  const filesErrorInBody = listQuery.isError && !hasData && !listQuery.isFetching;
  const filesError = (
    <Alert variant="destructive">
      <AlertTitle>{hasData ? "Failed to refresh files" : "Failed to load files"}</AlertTitle>
      <AlertDescription className="flex items-center gap-2">
        {STORAGE_HEALTH_ERROR_MESSAGE}
        <Button
          variant="outline"
          size="sm"
          disabled={listQuery.isFetching}
          aria-busy={listQuery.isFetching}
          onClick={() => listQuery.refetch()}
        >
          Retry
        </Button>
      </AlertDescription>
    </Alert>
  );
  const unknownHint =
    summaryQuery.data != null
      ? storageHealthUnknownHint({
          integrityEnabled: summaryQuery.data.integrity_check_enabled,
          unknown: summaryQuery.data.counts.unknown,
        })
      : null;

  return (
    <>
      <div>
        <p className="text-sm text-muted-foreground">
          {summaryQuery.data?.freshness_note ??
            "Library file condition. Integrity mismatch times are last import attempt, not audit time."}
        </p>
        {summaryQuery.data && (
          <p className="mt-1 text-xs text-muted-foreground">
            Integrity audit {summaryQuery.data.integrity_check_enabled ? "on" : "off"}
            {" · "}
            interval {summaryQuery.data.integrity_check_interval_hours}h
          </p>
        )}
      </div>

      {summaryQuery.isError && (
        <Alert variant="destructive">
          <AlertTitle>Failed to load storage</AlertTitle>
          <AlertDescription className="flex items-center gap-2">
            {STORAGE_HEALTH_ERROR_MESSAGE}
            <Button variant="outline" size="sm" onClick={() => summaryQuery.refetch()}>
              Retry
            </Button>
          </AlertDescription>
        </Alert>
      )}

      {countsView.status === "pending" && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <LoaderCircle className="h-4 w-4 animate-spin" />
          Loading summary…
        </div>
      )}

      {countsView.status === "success" && (
        <>
          {(summaryQuery.data?.volumes.length ?? 0) > 0 && (
            <div className="grid gap-3 sm:grid-cols-2">
              {summaryQuery.data?.volumes.map((volume) => {
                const pct = volumeUsedPercent({
                  used_bytes: volume.used_bytes,
                  total_bytes: volume.total_bytes,
                });
                return (
                  <Card key={`${volume.label}-${volume.path}`} size="sm">
                    <CardHeader>
                      <CardTitle>{volume.label}</CardTitle>
                      <CardDescription className="font-mono text-xs break-all">
                        {volume.path || "—"}
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="flex flex-col gap-2">
                      {volume.error ? (
                        <p className="text-sm text-muted-foreground">{volume.error}</p>
                      ) : (
                        <>
                          <p className="text-sm tabular-nums">
                            {formatBytes(volume.free_bytes)} free
                            {" · "}
                            {formatBytes(volume.used_bytes)} of {formatBytes(volume.total_bytes)}
                          </p>
                          {pct != null && (
                            <Progress value={pct}>
                              <ProgressLabel className="text-xs">
                                {Math.round(pct)}% used
                              </ProgressLabel>
                            </Progress>
                          )}
                        </>
                      )}
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            {summaryQuery.data?.libraries.map((lib) => (
              <Badge
                key={`${lib.kind}-${lib.name}-${lib.path}`}
                variant={lib.ok ? "outline" : "destructive"}
              >
                {lib.name} · {lib.kind}
                {lib.ok ? "" : ` · ${lib.error ?? "inaccessible"}`}
              </Badge>
            ))}
          </div>
          {(summaryQuery.data?.unconfigured_library_names.length ?? 0) > 0 && (
            <p className="text-xs text-muted-foreground">
              Unconfigured library names: {summaryQuery.data?.unconfigured_library_names.join(", ")}
              . Files were not marked missing.
            </p>
          )}
          {summaryQuery.data?.libraries.some((lib) => !lib.ok) && (
            <p className="text-xs text-muted-foreground">{STORAGE_HEALTH_COPY.inaccessible}</p>
          )}

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Link href={filterHref("missing")} className="text-left">
              <StatCard
                title="Missing"
                footer={
                  checkedAt ? `Checked ${new Date(checkedAt).toLocaleString()}` : "Not checked yet"
                }
              >
                {countsView.counts.missing}
              </StatCard>
            </Link>
            <Link href={filterHref("corrupt")} className="text-left">
              <StatCard title="Corrupt" footer="SHA1 mismatch stamps">
                {countsView.counts.corrupt}
              </StatCard>
            </Link>
            <Link href={filterHref("orphaned")} className="text-left">
              <StatCard title="Orphaned" footer="Ghost failed rows">
                {countsView.counts.orphaned}
              </StatCard>
            </Link>
            <div className="text-left">
              <Link href={filterHref("pending")} className="block">
                <StatCard title="Pending" footer="Acquisition recovery">
                  {countsView.counts.pending}
                </StatCard>
              </Link>
              <Link
                href={storageHealthImportsHref()}
                className="mt-1 inline-block text-xs text-muted-foreground underline"
              >
                Open Imports
              </Link>
            </div>
            <Link href={filterHref("unknown")} className="text-left">
              <StatCard
                title="Unknown"
                footer={
                  summaryQuery.data?.integrity_check_enabled
                    ? "Not yet hashed"
                    : STORAGE_HEALTH_COPY.hashingDisabled
                }
              >
                {countsView.counts.unknown}
              </StatCard>
            </Link>
            <div className="text-left">
              <StatCard title="Healthy" footer={`${countsView.counts.imported} imported`}>
                {countsView.counts.healthy}
              </StatCard>
            </div>
          </div>
          {unknownHint && <p className="text-xs text-muted-foreground">{unknownHint}</p>}
          <div className="flex flex-wrap items-center gap-3">
            <Button
              variant="outline"
              size="sm"
              disabled={checkStart !== null}
              onClick={() => void startCheck()}
            >
              {checkStart ? <LoaderCircle className="animate-spin" /> : <SearchCheck />}
              Check for Missing Files
            </Button>
            <p className="text-xs text-muted-foreground">{STORAGE_HEALTH_COPY.missingNote}</p>
          </div>
          {storageHealthAllClear(countsView.counts) && (
            <p className="text-sm text-muted-foreground">{STORAGE_HEALTH_COPY.allClear}</p>
          )}
        </>
      )}

      {listQuery.isError && hasData && filesError}

      <DataList<StorageHealthFile>
        data={listQuery.data?.items ?? []}
        getId={(row) => `${row.media_type}:${row.file_id}`}
        columns={columns}
        facets={facets}
        disableSelection
        listState={list}
        pageSize={50}
        pageSizeOptions={[20, 50, 100]}
        totalCount={listQuery.data?.total}
        onPaginationChange={URL_OWNS_PAGE}
        searchPlaceholder="Search titles or episodes…"
        loading={!hasData}
        errorContent={
          searchProblem !== null ? (
            <Alert>
              <AlertDescription>{STORAGE_SEARCH_INVALID_MESSAGE}</AlertDescription>
            </Alert>
          ) : filesErrorInBody ? (
            filesError
          ) : undefined
        }
        density="compact"
        emptyIcon={<HardDrive />}
        emptyTitle="No matching files"
        emptyDescription="Change the search or the filters."
        onRowOpen={openDetail}
      />

      <Sheet
        open={Boolean(parsed.detailMediaType && parsed.detailFileId)}
        onOpenChange={(open) => {
          if (!open) closeDetail();
        }}
      >
        <SheetContent side="right" className="w-96 overflow-y-auto sm:max-w-md">
          <SheetHeader>
            <SheetTitle>
              {detailQuery.data?.media_title || "File"}
              {detailQuery.data?.episode ? ` ${detailQuery.data.episode}` : ""}
            </SheetTitle>
            <SheetDescription>
              The condition of one library file. A repair never deletes a file.
            </SheetDescription>
          </SheetHeader>
          <div className="flex flex-col gap-3 px-4 pb-6">
            {detailQuery.isPending && (
              <div className="flex items-center gap-2 text-sm text-muted-foreground">
                <LoaderCircle className="h-4 w-4 animate-spin" />
                Loading…
              </div>
            )}
            {detailQuery.isError && (
              <p className="text-sm text-muted-foreground">{STORAGE_HEALTH_ERROR_MESSAGE}</p>
            )}
            {detailQuery.data && (
              <>
                <StatusPill
                  status={detailQuery.data.state}
                  label={STATE_LABELS[detailQuery.data.state]}
                />
                <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
                  <dt className="text-muted-foreground">Library</dt>
                  <dd>{detailQuery.data.library}</dd>
                  <dt className="text-muted-foreground">Quality</dt>
                  <dd>{qualityToString(detailQuery.data.quality)}</dd>
                  <dt className="text-muted-foreground">Variant</dt>
                  <dd>{detailQuery.data.variant_tag || "—"}</dd>
                  <dt className="text-muted-foreground">Import</dt>
                  <dd>{detailQuery.data.import_status}</dd>
                  <dt className="text-muted-foreground">Error</dt>
                  <dd className="break-all">{detailQuery.data.import_error || "—"}</dd>
                  <dt className="text-muted-foreground">SHA1</dt>
                  <dd className="font-mono text-xs break-all">{detailQuery.data.sha1 || "—"}</dd>
                  <dt className="text-muted-foreground">Path</dt>
                  <dd className="font-mono text-xs break-all">{detailQuery.data.path || "—"}</dd>
                </dl>
                <div className="flex flex-col gap-2">
                  {STORAGE_REPAIRS[detailQuery.data.state]?.map((step) => (
                    <Button
                      key={step.action}
                      size="sm"
                      disabled={repairing}
                      onClick={() => void repair(detailQuery.data, step)}
                    >
                      {step.label}
                    </Button>
                  ))}
                  <Button
                    variant="outline"
                    size="sm"
                    render={
                      <Link
                        href={storageHealthTitleHref(
                          detailQuery.data.media_type,
                          detailQuery.data.media_id,
                        )}
                      />
                    }
                  >
                    Open title
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    render={<Link href={storageHealthImportsHref()} />}
                  >
                    Open Imports
                  </Button>
                </div>
              </>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
