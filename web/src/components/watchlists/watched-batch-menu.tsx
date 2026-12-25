"use client";

import * as React from "react";
import { Eye, EyeOff } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { DropdownMenuItem } from "@/components/ui/dropdown-menu";
import { useSetSeasonWatched, useSetShowWatched } from "@/hooks/use-watched-state";
import { useFeatures } from "@/components/providers/features-provider";
import { getWatchedButtonA11y, WatchedMenu } from "@/components/watchlists/watched-button";
import { watchlistOverflowActionsEnabled } from "@/lib/watchlists";

export function ShowWatchedMenu({ showId }: { showId: string }) {
  const setShowWatched = useSetShowWatched();
  const [confirmOpen, setConfirmOpen] = React.useState(false);

  return (
    <>
      <WatchedMenu>
        <DropdownMenuItem
          disabled={setShowWatched.isPending}
          onClick={() => setShowWatched.mutate({ show_id: showId, watched: true })}
        >
          <Eye className="size-4" />
          Mark show watched
        </DropdownMenuItem>
        <DropdownMenuItem disabled={setShowWatched.isPending} onClick={() => setConfirmOpen(true)}>
          <EyeOff className="size-4" />
          Mark show unwatched
        </DropdownMenuItem>
      </WatchedMenu>

      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Mark the show unwatched?</AlertDialogTitle>
            <AlertDialogDescription>
              Every episode except the specials becomes unwatched for your account.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <Button
              onClick={() => {
                setShowWatched.mutate({ show_id: showId, watched: false });
                setConfirmOpen(false);
              }}
            >
              Mark unwatched
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export function SeasonWatchedMenuItems({
  showId,
  seasonNumber,
}: {
  showId: string;
  seasonNumber: number;
}) {
  const { watchlists, custom_lists } = useFeatures();
  const { markWatched } = watchlistOverflowActionsEnabled({ watchlists, custom_lists });
  const setSeasonWatched = useSetSeasonWatched();
  const pending = setSeasonWatched.isPending;

  if (!markWatched) return null;

  return (
    <>
      <DropdownMenuItem
        disabled={pending}
        onClick={() =>
          setSeasonWatched.mutate({
            show_id: showId,
            season_number: seasonNumber,
            watched: true,
          })
        }
      >
        <Eye className="size-4" />
        {getWatchedButtonA11y(false).label}
      </DropdownMenuItem>
      <DropdownMenuItem
        disabled={pending}
        onClick={() =>
          setSeasonWatched.mutate({
            show_id: showId,
            season_number: seasonNumber,
            watched: false,
          })
        }
      >
        <EyeOff className="size-4" />
        {getWatchedButtonA11y(true).label}
      </DropdownMenuItem>
    </>
  );
}
