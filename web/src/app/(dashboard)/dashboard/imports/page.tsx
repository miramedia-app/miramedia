"use client";

import * as React from "react";
import { useSearchParams } from "next/navigation";
import {
  FolderInput,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  ScanLine,
  TriangleAlert,
} from "lucide-react";

import { DashboardHeader } from "@/components/dashboard-header";
import { Button } from "@/components/ui/button";
import { ManualMapDialog } from "@/components/imports/manual-map-dialog";
import { ChooseDestinationDialog } from "@/components/imports/choose-destination-dialog";
import { ImportRowActions } from "@/components/imports/import-row-actions";
import {
  IMPORT_FACETS,
  IMPORT_GROUPINGS,
  ImportExpandedContent,
  buildImportColumns,
  buildImportMobileActions,
  isImportExpandable,
} from "@/components/imports/import-list-config";
import {
  DataList,
  DataListEmpty,
  DataListRefreshError,
  readListPagination,
} from "@/components/data-list";
import type { BulkAction, FacetDef } from "@/components/data-list";
import { useImportsQueue } from "@/hooks/use-imports-queue";
import type { ImportItem, ScanImport } from "@/lib/imports";

// Server-enforced cap on raw search text (`q` max_length, in code points).
const IMPORTS_SEARCH_MAX_LENGTH = 200;

// Search text filters server-side (no client `searchMatch`): the server pages
// the matches within the selected tab. While searching, the Status facet stays
// the tab control but must not re-filter that page; the kind facet and
// groupings are page-local, so they are suspended (an active kind chip is kept
// and applies again once the search clears).
const SEARCH_FACETS: FacetDef<ImportItem>[] = IMPORT_FACETS.filter((f) => f.id === "bucket").map(
  (f) => ({ ...f, predicate: () => true }),
);

// DataList pages on the server when `onPaginationChange` is set; the URL owns the page.
const URL_OWNS_PAGE = () => {};

export default function ImportsPage() {
  const searchParams = useSearchParams();
  // The request is the URL that DataList commits (debounced, with search and
  // filter edits resetting the page in the same write), so tab, text and page
  // always change together.
  const filterParam = searchParams.get("f");
  const searchText = searchParams.get("q") ?? "";
  const { page, pageSize } = readListPagination(searchParams);
  const {
    searchQuery,
    items,
    totalCount,
    isLoading,
    listView,
    refreshFailed,
    refetchList,
    scanState,
    busyId,
    stagedByScan,
    setStagedByScan,
    queuedScanIds,
    effectiveChoiceFor,
    refreshAll,
    triggerScan,
    resolveTorrentRetry,
    pickScanCandidate,
    pickProviderCandidate,
    resolveIntegrity,
    ignoreItem,
    bulkRetry,
    bulkImport,
  } = useImportsQueue(filterParam, page, pageSize, searchText);
  const searching = searchQuery.length > 0;

  const [mapDialogTorrent, setMapDialogTorrent] = React.useState<{
    id: string;
    title: string;
  } | null>(null);
  const [candidateModalScan, setCandidateModalScan] = React.useState<ScanImport | null>(null);

  const clearStaged = React.useCallback(
    (scanId: string) => {
      setStagedByScan((prev) => {
        const next = { ...prev };
        delete next[scanId];
        return next;
      });
    },
    [setStagedByScan],
  );

  const columns = React.useMemo(
    () =>
      buildImportColumns({
        stagedByScan,
        onChooseDestination: (it) => setCandidateModalScan(it as ScanImport),
      }),
    [stagedByScan],
  );

  const bulkActions = React.useMemo<BulkAction<ImportItem>[]>(
    () => [
      {
        id: "import",
        label: "Import",
        icon: <FolderInput className="h-3.5 w-3.5" />,
        onRun: (items) => void bulkImport(items),
      },
      {
        id: "retry",
        label: "Retry",
        icon: <RotateCcw className="h-3.5 w-3.5" />,
        variant: "secondary",
        onRun: (items) => void bulkRetry(items),
      },
    ],
    [bulkImport, bulkRetry],
  );

  const mobileActions = React.useCallback(
    (it: ImportItem) =>
      buildImportMobileActions(it, {
        busyId,
        queuedScanIds,
        effectiveChoiceFor,
        onChooseDestination: (item) => setCandidateModalScan(item),
        onResolveIntegrity: (item, action) => void resolveIntegrity(item, action),
        onMapTorrent: setMapDialogTorrent,
        onRetryTorrent: (item) => void resolveTorrentRetry(item),
        onIgnore: (item) => void ignoreItem(item),
        onPickScanCandidate: (item, c) => void pickScanCandidate(item, c),
        onPickProviderCandidate: (item, c) => void pickProviderCandidate(item, c),
        onClearStaged: clearStaged,
      }),
    [
      busyId,
      queuedScanIds,
      effectiveChoiceFor,
      resolveIntegrity,
      resolveTorrentRetry,
      ignoreItem,
      pickScanCandidate,
      pickProviderCandidate,
      clearStaged,
    ],
  );

  const renderRowActions = React.useCallback(
    (it: ImportItem) => (
      <ImportRowActions
        item={it}
        busyId={busyId}
        queuedScanIds={queuedScanIds}
        effectiveChoiceFor={effectiveChoiceFor}
        onResolveIntegrity={(item, action) => void resolveIntegrity(item, action)}
        onMapTorrent={setMapDialogTorrent}
        onRetryTorrent={(item) => void resolveTorrentRetry(item)}
        onIgnore={(item) => void ignoreItem(item)}
        onPickScanCandidate={(item, c) => void pickScanCandidate(item, c)}
        onPickProviderCandidate={(item, c) => void pickProviderCandidate(item, c)}
        onClearStaged={clearStaged}
      />
    ),
    [
      busyId,
      queuedScanIds,
      effectiveChoiceFor,
      resolveIntegrity,
      resolveTorrentRetry,
      ignoreItem,
      pickScanCandidate,
      pickProviderCandidate,
      clearStaged,
    ],
  );

  return (
    <>
      <DashboardHeader
        crumbs={[{ label: "Dashboard", href: "/dashboard" }, { label: "Imports" }]}
      />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">
        {refreshFailed && (
          <DataListRefreshError
            title="Failed to refresh imports"
            onRetry={() => void refetchList()}
          />
        )}
        <DataList<ImportItem>
          data={items}
          getId={(it) => it.id}
          columns={columns}
          pageSize={50}
          totalCount={totalCount}
          onPaginationChange={URL_OWNS_PAGE}
          searchPlaceholder="Search or filter imports…"
          loading={isLoading && items.length === 0}
          density="rich"
          groupings={searching ? undefined : IMPORT_GROUPINGS}
          defaultGroupId="bucket"
          collapseStorageKey="imports"
          facets={searching ? SEARCH_FACETS : IMPORT_FACETS}
          selectAllLabel={searching ? "Select page" : undefined}
          selectionResetKey={searchQuery}
          searchMaxLength={IMPORTS_SEARCH_MAX_LENGTH}
          errorContent={
            listView === "error" ? (
              <DataListEmpty
                icon={<TriangleAlert />}
                title="Imports could not be loaded"
                description="The import list request failed. Check that the backend is reachable."
                action={
                  <Button variant="outline" size="sm" onClick={() => void refetchList()}>
                    Retry
                  </Button>
                }
              />
            ) : undefined
          }
          emptyIcon={<FolderInput />}
          emptyTitle="No imports yet"
          emptyDescription="Run a scan to surface library candidates."
          toolbarTrailing={
            <>
              <Button
                size="default"
                variant="outline"
                className="text-xs"
                onClick={() => void triggerScan()}
                disabled={scanState === "running"}
              >
                {scanState === "running" ? (
                  <LoaderCircle className="mr-1 h-4 w-4 animate-spin" />
                ) : (
                  <ScanLine className="mr-1 h-4 w-4" />
                )}
                Scan
              </Button>
              <Button
                size="default"
                variant="outline"
                className="text-xs"
                onClick={refreshAll}
                disabled={isLoading}
              >
                {isLoading ? (
                  <LoaderCircle className="mr-1 h-4 w-4 animate-spin" />
                ) : (
                  <RefreshCw className="mr-1 h-4 w-4" />
                )}
                Refresh
              </Button>
            </>
          }
          bulkActions={bulkActions}
          isExpandable={isImportExpandable}
          expandedContent={(it) => <ImportExpandedContent item={it} />}
          rowActions={renderRowActions}
          mobileActions={mobileActions}
        />
      </main>

      {mapDialogTorrent && (
        <ManualMapDialog
          torrentId={mapDialogTorrent.id}
          torrentTitle={mapDialogTorrent.title}
          open={mapDialogTorrent !== null}
          onOpenChange={(open) => {
            if (!open) setMapDialogTorrent(null);
          }}
          onApplied={() => {
            setMapDialogTorrent(null);
            refreshAll();
          }}
        />
      )}

      <ChooseDestinationDialog
        scan={candidateModalScan}
        busyId={busyId}
        stagedByScan={stagedByScan}
        onStage={(scanId, choice) => {
          setStagedByScan((prev) => ({ ...prev, [scanId]: choice }));
          setCandidateModalScan(null);
        }}
        onOpenChange={(open) => {
          if (!open) setCandidateModalScan(null);
        }}
      />
    </>
  );
}
