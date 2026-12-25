"use client";

import * as React from "react";

import type { DeleteTarget } from "@/lib/show-detail";

/** The state of the `DeleteConfirmDialog` of a show or movie page. */
export function useDeleteDialog() {
  const [target, setTarget] = React.useState<DeleteTarget | null>(null);
  const [confirmText, setConfirmText] = React.useState("");
  const [deleting, setDeleting] = React.useState(false);
  const [blockSource, setBlockSource] = React.useState(false);

  const open = React.useCallback((next: DeleteTarget) => {
    setTarget(next);
    setConfirmText("");
    setBlockSource(false);
  }, []);
  const close = React.useCallback(() => {
    setTarget(null);
    setConfirmText("");
  }, []);

  return {
    target,
    confirmText,
    setConfirmText,
    confirmed: confirmText.toLowerCase() === "delete",
    deleting,
    setDeleting,
    blockSource,
    setBlockSource,
    open,
    close,
  };
}

export type DeleteDialogState = ReturnType<typeof useDeleteDialog>;
