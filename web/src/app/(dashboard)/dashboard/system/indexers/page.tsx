"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { Network, Plus, TriangleAlert } from "lucide-react";

import { DashboardHeader } from "@/components/dashboard-header";
import { Button } from "@/components/ui/button";
import { DataList, DataListEmpty, DataListRefreshError } from "@/components/data-list";
import { getSystemSettings } from "@/lib/api/gen/endpoints/system/system";
import { useIndexerSites } from "@/hooks/use-indexer-sites";
import { useIndexerSiteTest } from "@/hooks/use-indexer-site-test";
import {
  INDEXER_FACETS,
  INDEXER_GROUPINGS,
  INDEXER_SORT_OPTIONS,
  IndexerRowActions,
  buildIndexerBulkActions,
  buildIndexerColumns,
  buildIndexerMobileActions,
  indexerSearchMatch,
} from "@/components/providers/indexer-list-config";
import { AddIndexerDialog } from "@/components/providers/add-indexer-dialog";
import { EditIndexerDialog } from "@/components/providers/edit-indexer-dialog";
import { ManageUrlsDialog } from "@/components/providers/manage-urls-dialog";
import { duplicateSources, siteRateLimit, type Site } from "@/lib/indexers";
import { IndexerCheckDetails } from "@/components/providers/indexer-check-details";

export default function IndexersPage() {
  const sitesApi = useIndexerSites();
  const {
    sitesQuery,
    sites,
    updateSite,
    deleteSite,
    invalidateSites,
    addOpen,
    setAddOpen,
    addLoading,
    newSite,
    setNewSite,
    addSite,
    editOpen,
    setEditOpen,
    editLoading,
    editSite,
    setEditSite,
    openEdit,
    saveEdit,
    urlOpen,
    setUrlOpen,
    urlLoading,
    urlSite,
    urlMirrors,
    urlHealth,
    urlActive,
    newUrl,
    setNewUrl,
    openUrls,
    setActiveUrl,
    toggleMirror,
    moveMirror,
    addUrl,
    removeUrl,
    saveUrls,
  } = sitesApi;

  const { testingId, testSite } = useIndexerSiteTest(invalidateSites);
  const [checkId, setCheckId] = React.useState<string | null>(null);
  const openHealth = React.useCallback((site: Site) => setCheckId(site.id), []);
  const selected = sites.find((site) => site.id === checkId);
  const duplicates = duplicateSources(sites);

  // Re-enable the button at the server's deadline without polling a provider.
  const [clock, tick] = React.useReducer((value: number) => value + 1, 0);
  React.useEffect(() => {
    const now = Date.now();
    const next = Math.min(...sites.map(siteRateLimit).filter((at) => at > now));
    if (!Number.isFinite(next)) return;
    const timer = window.setTimeout(tick, Math.min(86400000, next - now + 1));
    return () => window.clearTimeout(timer);
  }, [sites, clock]);

  // Whether Cloudflare bypass is enabled in system settings. When disabled, the
  // per-indexer Cloudflare toggle is hidden. Defaults to shown until loaded.
  const settingsQuery = useQuery({
    queryKey: ["system", "settings"],
    queryFn: async ({ signal }) => {
      const data = await getSystemSettings({ signal });
      return (data ?? {}) as { cloudflare?: { enabled?: boolean } };
    },
    staleTime: 5 * 60 * 1000,
  });
  const cfEnabled = settingsQuery.data?.cloudflare?.enabled ?? true;
  const loadError = sitesQuery.isError && !sitesQuery.data ? "Failed to load indexers" : null;

  const columns = React.useMemo(
    () => buildIndexerColumns({ updateSite, openUrls, openHealth }),
    [updateSite, openUrls, openHealth],
  );
  const bulkActions = React.useMemo(
    () => buildIndexerBulkActions(invalidateSites),
    [invalidateSites],
  );

  const mobileActions = React.useCallback(
    (site: Site) =>
      buildIndexerMobileActions(site, {
        testingId,
        onTest: testSite,
        onEdit: openEdit,
        onManageUrls: openUrls,
        onToggleEnabled: (s) => void updateSite(s.id, { enabled: !s.enabled }),
        onDelete: (id, name) => void deleteSite(id, name),
      }),
    [testingId, testSite, openEdit, openUrls, updateSite, deleteSite],
  );

  const renderRowActions = React.useCallback(
    (site: Site) => (
      <IndexerRowActions
        site={site}
        testingId={testingId}
        onTest={testSite}
        onEdit={openEdit}
        onManageUrls={openUrls}
        onDelete={(id, name) => void deleteSite(id, name)}
      />
    ),
    [testingId, testSite, openEdit, openUrls, deleteSite],
  );

  return (
    <>
      <DashboardHeader
        crumbs={[
          { label: "Dashboard", href: "/dashboard" },
          { label: "System", href: "/dashboard/system/users" },
          { label: "Indexers" },
        ]}
      />
      <main className="flex w-full flex-col gap-4 p-4 pt-0">
        {sitesQuery.isError && sitesQuery.data && (
          <DataListRefreshError
            title="Failed to refresh indexers"
            onRetry={() => void sitesQuery.refetch()}
          />
        )}
        {!!duplicates.length && (
          <p className="rounded-lg border px-4 py-3 text-sm" role="status">
            These custom sites share a server with a built-in indexer. Check for duplicate searches
            before you enable both. {duplicates.join(", ")}
          </p>
        )}
        {loadError ? (
          <DataListEmpty
            icon={<TriangleAlert />}
            title={loadError}
            description="Check that the backend is reachable, then retry."
            action={
              <Button variant="outline" size="sm" onClick={() => sitesQuery.refetch()}>
                Retry
              </Button>
            }
          />
        ) : (
          <DataList<Site>
            savedViews="indexers"
            data={sites}
            getId={(s) => s.id}
            searchPlaceholder="Search or filter indexers…"
            searchMatch={indexerSearchMatch}
            facets={INDEXER_FACETS}
            sortOptions={INDEXER_SORT_OPTIONS}
            defaultSort="name-asc"
            groupings={INDEXER_GROUPINGS}
            defaultGroupId="type"
            bulkActions={bulkActions}
            loading={sitesQuery.isLoading}
            density="rich"
            emptyIcon={<Network />}
            emptyTitle="No indexers configured"
            emptyDescription="Add a Torznab-compatible site to start searching."
            toolbarTrailing={
              <Button size="default" className="gap-1 text-xs" onClick={() => setAddOpen(true)}>
                <Plus className="h-4 w-4" />
                Add Indexer
              </Button>
            }
            columns={columns}
            rowActions={renderRowActions}
            mobileActions={mobileActions}
            mobileActionsTitle={(s) => s.name}
          />
        )}
      </main>

      {selected && (
        <IndexerCheckDetails
          site={selected}
          testing={testingId === selected.id}
          onUpdated={invalidateSites}
          onTest={testSite}
          onClose={() => setCheckId(null)}
        />
      )}
      <AddIndexerDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        newSite={newSite}
        setNewSite={setNewSite}
        loading={addLoading}
        onAdd={addSite}
        cfEnabled={cfEnabled}
      />

      <EditIndexerDialog
        open={editOpen}
        onOpenChange={setEditOpen}
        editSite={editSite}
        setEditSite={setEditSite}
        loading={editLoading}
        onSave={saveEdit}
        cfEnabled={cfEnabled}
      />

      <ManageUrlsDialog
        open={urlOpen}
        onOpenChange={setUrlOpen}
        urlSite={urlSite}
        mirrors={urlMirrors}
        health={urlHealth}
        activeUrl={urlActive}
        newUrl={newUrl}
        setNewUrl={setNewUrl}
        loading={urlLoading}
        onSetActive={setActiveUrl}
        onToggle={toggleMirror}
        onMove={moveMirror}
        onAddUrl={addUrl}
        onRemoveUrl={removeUrl}
        onSave={saveUrls}
      />
    </>
  );
}
