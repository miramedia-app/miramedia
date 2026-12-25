"use client";

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import {
  createIndexerSite,
  deleteIndexerSite,
  getMirrorHealth,
  listIndexerSites,
  updateIndexerSite,
} from "@/lib/api/gen/endpoints/indexers/indexers";
import { apiErrorDetail } from "@/lib/api/error-detail";
import {
  type MirrorEntry,
  type Site,
  siteMirrors,
  activateMirror,
  toggleMirrorEnabled,
  moveMirrorEntry,
  addUserMirror,
  removeMirror,
} from "@/lib/indexers";

const SITES_KEY = ["indexers", "sites"];

export interface NewSiteForm {
  name: string;
  url: string;
  api_key: string;
  supports_tv: boolean;
  supports_movies: boolean;
  cloudflare_protected: boolean;
  enabled: boolean;
}

const EMPTY_NEW_SITE: NewSiteForm = {
  name: "",
  url: "",
  api_key: "",
  supports_tv: true,
  supports_movies: true,
  cloudflare_protected: false,
  enabled: true,
};

/**
 * Indexer-sites data layer: the sites query, the shared update mutation, and
 * the add / edit / URL-management dialog state plus their submit handlers.
 * Query key, request payloads, invalidation, and toast copy are preserved
 * exactly from the original page.
 */
export function useIndexerSites() {
  const qc = useQueryClient();

  const sitesQuery = useQuery({
    queryKey: SITES_KEY,
    queryFn: async ({ signal }) => {
      const data = await listIndexerSites({ signal });
      return (data ?? []) as unknown as Site[];
    },
  });
  const sites = sitesQuery.data ?? [];

  const updateSite = React.useCallback(
    async (siteId: string, body: Record<string, unknown>) => {
      try {
        await updateIndexerSite(siteId, body as never);
      } catch (err) {
        toast.error(apiErrorDetail(err, "Failed to update site"));
        return;
      }
      await qc.invalidateQueries({ queryKey: SITES_KEY });
    },
    [qc],
  );

  // ── Add dialog ──────────────────────────────────────────────────────────
  const [addOpen, setAddOpen] = React.useState(false);
  const [addLoading, setAddLoading] = React.useState(false);
  const [newSite, setNewSite] = React.useState<NewSiteForm>(EMPTY_NEW_SITE);

  const addSite = React.useCallback(async () => {
    setAddLoading(true);
    try {
      await createIndexerSite({
        name: newSite.name,
        url: newSite.url,
        available_urls: [newSite.url],
        api_key: newSite.api_key,
        supports_tv: newSite.supports_tv,
        supports_movies: newSite.supports_movies,
        cloudflare_protected: newSite.cloudflare_protected,
        site_type: "torznab",
        enabled: newSite.enabled,
        categories_tv: "5000",
        categories_movies: "2000",
        priority: 100,
      } as never);
      toast.success(`Added indexer site "${newSite.name}"`);
      setAddOpen(false);
      setNewSite(EMPTY_NEW_SITE);
      await qc.invalidateQueries({ queryKey: SITES_KEY });
    } catch {
      toast.error("Failed to add site");
    } finally {
      setAddLoading(false);
    }
  }, [newSite, qc]);

  const deleteSite = React.useCallback(
    async (siteId: string, siteName: string) => {
      try {
        await deleteIndexerSite(siteId);
      } catch {
        toast.error("Failed to delete site");
        return;
      }
      toast.success(`Deleted "${siteName}"`);
      await qc.invalidateQueries({ queryKey: SITES_KEY });
    },
    [qc],
  );

  // ── Edit dialog ─────────────────────────────────────────────────────────
  const [editOpen, setEditOpen] = React.useState(false);
  const [editLoading, setEditLoading] = React.useState(false);
  const [editSite, setEditSite] = React.useState<Site | null>(null);
  // A new number for each opened dialog, so a late save does not close the next one.
  const editSession = React.useRef(0);

  const openEdit = React.useCallback((site: Site) => {
    editSession.current += 1;
    setEditLoading(false);
    setEditSite({ ...site });
    setEditOpen(true);
  }, []);

  const saveEdit = React.useCallback(async () => {
    if (!editSite) return;
    const session = editSession.current;
    setEditLoading(true);
    try {
      await updateIndexerSite(editSite.id, {
        name: editSite.name,
        url: editSite.url,
        api_key: editSite.api_key,
        supports_tv: editSite.supports_tv,
        supports_movies: editSite.supports_movies,
        cloudflare_protected: editSite.cloudflare_protected,
        enabled: editSite.enabled,
        priority: Number.isFinite(editSite.priority) ? editSite.priority : 100,
      } as never);
      toast.success(`Updated "${editSite.name}"`);
      if (editSession.current === session) {
        setEditOpen(false);
        setEditSite(null);
      }
      await qc.invalidateQueries({ queryKey: SITES_KEY });
    } catch (err) {
      toast.error(apiErrorDetail(err, "Failed to update site"));
    } finally {
      if (editSession.current === session) setEditLoading(false);
    }
  }, [editSite, qc]);

  // ── Mirror management dialog ──────────────────────────────────────────────
  // Edits are staged locally (reorder / enable / add / delete) and committed as
  // one PUT of the full mirror list. The backend enforces the rules: seeded
  // mirrors can be reordered/disabled but not deleted; the active URL must stay
  // present and enabled.
  const [urlOpen, setUrlOpen] = React.useState(false);
  const [urlLoading, setUrlLoading] = React.useState(false);
  const [urlSite, setUrlSite] = React.useState<Site | null>(null);
  const [urlMirrors, setUrlMirrors] = React.useState<MirrorEntry[]>([]);
  const [urlActive, setUrlActive] = React.useState("");
  const [newUrl, setNewUrl] = React.useState("");
  const urlSession = React.useRef(0);

  const healthQuery = useQuery({
    queryKey: ["indexers", "mirror-health", urlSite?.id],
    queryFn: ({ signal }) => getMirrorHealth(urlSite!.id, { signal }),
    enabled: urlOpen && urlSite?.site_type === "native",
    staleTime: 0,
  });

  const openUrls = React.useCallback((site: Site) => {
    urlSession.current += 1;
    setUrlLoading(false);
    setUrlSite(site);
    setUrlMirrors(siteMirrors(site).map((m) => ({ ...m })));
    setUrlActive(site.url);
    setNewUrl("");
    setUrlOpen(true);
  }, []);

  // Selecting an active mirror also enables it — the active URL cannot be off.
  const setActiveUrl = React.useCallback((url: string) => {
    setUrlActive(url);
    setUrlMirrors((prev) => activateMirror(prev, url));
  }, []);

  const toggleMirror = React.useCallback(
    (url: string) => {
      const edit = toggleMirrorEnabled(urlMirrors, urlActive, url);
      if (!edit.ok) {
        toast.error(edit.error);
        return;
      }
      setUrlMirrors(edit.mirrors);
    },
    [urlActive, urlMirrors],
  );

  const moveMirror = React.useCallback((index: number, dir: -1 | 1) => {
    setUrlMirrors((prev) => moveMirrorEntry(prev, index, dir));
  }, []);

  const addUrl = React.useCallback(() => {
    const edit = addUserMirror(urlMirrors, newUrl, { originOnly: urlSite?.site_type === "native" });
    if (!edit.ok) {
      if (edit.error) toast.error(edit.error);
      return;
    }
    setUrlMirrors(edit.mirrors);
    setNewUrl("");
  }, [newUrl, urlMirrors, urlSite]);

  const removeUrl = React.useCallback(
    (url: string) => {
      const edit = removeMirror(urlMirrors, urlActive, url);
      if (!edit.ok) {
        toast.error(edit.error);
        return;
      }
      setUrlMirrors(edit.mirrors);
    },
    [urlActive, urlMirrors],
  );

  const saveUrls = React.useCallback(async () => {
    if (!urlSite) return;
    const session = urlSession.current;
    setUrlLoading(true);
    try {
      await updateIndexerSite(urlSite.id, { url: urlActive, mirrors: urlMirrors } as never);
      toast.success("Mirrors updated");
      if (urlSession.current === session) setUrlOpen(false);
      await qc.invalidateQueries({ queryKey: SITES_KEY });
    } catch (err) {
      toast.error(apiErrorDetail(err, "Failed to update mirrors"));
    } finally {
      if (urlSession.current === session) setUrlLoading(false);
    }
  }, [urlSite, urlActive, urlMirrors, qc]);

  const invalidateSites = React.useCallback(() => {
    void qc.invalidateQueries({ queryKey: SITES_KEY });
  }, [qc]);

  return {
    qc,
    sitesQuery,
    sites,
    updateSite,
    deleteSite,
    invalidateSites,
    // add
    addOpen,
    setAddOpen,
    addLoading,
    newSite,
    setNewSite,
    addSite,
    // edit
    editOpen,
    setEditOpen,
    editLoading,
    editSite,
    setEditSite,
    openEdit,
    saveEdit,
    // mirrors
    urlOpen,
    setUrlOpen,
    urlLoading,
    urlSite,
    urlMirrors,
    urlHealth: healthQuery.data ?? [],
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
  };
}
