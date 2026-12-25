"use client";

import * as React from "react";
import { Eye, EyeOff, RotateCcw } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useFeatures } from "@/components/providers/features-provider";
import { useClearWatchedOverride, useSetWatched, useWatchedState } from "@/hooks/use-watched-state";
import type { MediaKind } from "@/lib/api/gen/models";
import { watchlistOverflowActionsEnabled } from "@/lib/watchlists";

export function getWatchedButtonA11y(watched: boolean) {
  return {
    "aria-pressed": watched,
    label: watched ? "Mark unwatched" : "Mark watched",
  } as const;
}

/** "Watched" button of a detail page. The items are in the menu. */
export function WatchedMenu({ children }: { children: React.ReactNode }) {
  const { watchlists, custom_lists } = useFeatures();
  if (!watchlistOverflowActionsEnabled({ watchlists, custom_lists }).markWatched) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={
          <Button variant="outline" size="sm">
            <Eye className="h-4 w-4" />
            Watched
          </Button>
        }
      />
      <DropdownMenuContent align="start">{children}</DropdownMenuContent>
    </DropdownMenu>
  );
}

export function WatchedMenuItems({
  mediaKind,
  mediaId,
}: {
  mediaKind: MediaKind;
  mediaId: string;
}) {
  const { watchlists, custom_lists } = useFeatures();
  const { markWatched } = watchlistOverflowActionsEnabled({ watchlists, custom_lists });
  const setWatched = useSetWatched();
  const clearOverride = useClearWatchedOverride();
  const pending = setWatched.isPending || clearOverride.isPending;
  const { data: state } = useWatchedState(mediaKind, mediaId, markWatched);

  function mark(next: boolean) {
    setWatched.mutate({
      media_kind: mediaKind,
      media_id: mediaId,
      watched: next,
    });
  }

  if (!markWatched) return null;

  return (
    <>
      <DropdownMenuItem disabled={pending} onClick={() => mark(true)}>
        <Eye className="size-4" />
        {getWatchedButtonA11y(false).label}
      </DropdownMenuItem>
      <DropdownMenuItem disabled={pending} onClick={() => mark(false)}>
        <EyeOff className="size-4" />
        {getWatchedButtonA11y(true).label}
      </DropdownMenuItem>
      {state?.source === "manual" && (
        <DropdownMenuItem
          disabled={pending}
          onClick={() => clearOverride.mutate({ media_kind: mediaKind, media_id: mediaId })}
        >
          <RotateCcw className="size-4" />
          Clear manual status
        </DropdownMenuItem>
      )}
    </>
  );
}
