"use client";

import * as React from "react";

import type { RichTorrent } from "@/lib/api/gen/models";
import { getTorrentStatusString } from "@/lib/utils";

/** The selected rows of the torrent list of one show or movie. */
export function useTorrentSelection(torrents: RichTorrent[]) {
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  const ids = React.useMemo(() => torrents.map((t) => t.id!).filter(Boolean), [torrents]);
  const selectedIds = ids.filter((id) => selected.has(id));
  const withStatus = (status: string) =>
    torrents
      .filter((t) => t.id && selected.has(t.id) && getTorrentStatusString(t.status) === status)
      .map((t) => t.id!);

  const clear = React.useCallback(() => setSelected(new Set()), []);

  const toggleAll = React.useCallback(
    (checked: boolean) => setSelected(new Set(checked ? ids : [])),
    [ids],
  );

  const toggleRow = React.useCallback((id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  }, []);

  return {
    selected,
    setSelected,
    selectedIds,
    allSelected: ids.length > 0 && selectedIds.length === ids.length,
    someSelected: selectedIds.length > 0 && selectedIds.length < ids.length,
    pausableIds: withStatus("Downloading"),
    startableIds: withStatus("Paused"),
    clear,
    toggleAll,
    toggleRow,
  };
}

export type TorrentSelection = ReturnType<typeof useTorrentSelection>;
