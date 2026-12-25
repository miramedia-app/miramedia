"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookmarkIcon, LoaderCircle, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
} from "@/components/ui/responsive-dialog";
import {
  deleteSavedView,
  listSavedViews,
  renameSavedView,
  saveView,
} from "@/lib/api/gen/endpoints/saved-views/saved-views";
import type { SavedViewRead } from "@/lib/api/gen/models";
import { ApiError } from "@/lib/api/fetch";
import type { ListFiltersState } from "./use-list-filters";

function showError(error: Error) {
  toast.error(error instanceof ApiError ? error.message : "The server did not answer.");
}

/** The named filters, sort and group of one list. They follow the user to each device. */
export function SavedViewsMenu({
  list,
  state,
}: {
  /** The name of the list on the server, for example "movies". */
  list: string;
  state: Pick<ListFiltersState, "viewQuery" | "applyView">;
}) {
  const qc = useQueryClient();
  const queryKey = ["saved-views", list] as const;
  const [open, setOpen] = React.useState(false);
  const [editing, setEditing] = React.useState<{ view?: SavedViewRead; name: string } | null>(null);
  const views = useQuery({
    queryKey,
    queryFn: ({ signal }) => listSavedViews({ list_name: list }, { signal }),
    enabled: open,
  });
  const active = views.data?.find((view) => view.query === state.viewQuery);
  const refresh = () => qc.invalidateQueries({ queryKey });

  const store = useMutation({
    mutationFn: async ({ view, name }: { view?: SavedViewRead; name: string }) => {
      if (view) return renameSavedView(view.id, { name });
      const body = { list_name: list, name, query: state.viewQuery };
      try {
        return await saveView(body);
      } catch (error) {
        const taken = views.data?.some((v) => v.name.toLowerCase() === name.toLowerCase());
        if (!(error instanceof ApiError && error.status === 409 && taken)) throw error;
      }
      const confirmed = await confirmAction({
        title: `Replace the view "${name}"?`,
        description: "The view gets the current search, filters, sort order, and group.",
        confirmLabel: "Replace",
      });
      return confirmed ? saveView({ ...body, replace: true }) : null;
    },
    onSuccess: (view) => {
      if (!view) return;
      setEditing(null);
      toast.success(`Saved the view "${view.name}"`);
    },
    onError: showError,
    onSettled: refresh,
  });

  async function remove(view: SavedViewRead) {
    const confirmed = await confirmAction({
      title: `Delete the view "${view.name}"?`,
      description: "Titles and files do not change.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!confirmed) return;
    await deleteSavedView(view.id).catch(showError);
    await refresh();
  }

  return (
    <>
      <DropdownMenu open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger
          render={
            <Button variant="outline" className="gap-1 text-xs">
              <BookmarkIcon className="h-4 w-4" />
              <span className="max-sm:sr-only">Views</span>
            </Button>
          }
        />
        <DropdownMenuContent align="end" className="w-64">
          <DropdownMenuGroup>
            <DropdownMenuLabel>Saved views</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={state.viewQuery} onValueChange={state.applyView}>
              <DropdownMenuRadioItem value="" closeOnClick>
                Default
              </DropdownMenuRadioItem>
              {views.data?.map((view) => (
                <DropdownMenuRadioItem key={view.id} value={view.query} closeOnClick>
                  <span className="truncate">{view.name}</span>
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
            {views.isError ? (
              <p role="alert" className="px-2 py-1.5 text-sm text-destructive">
                The views could not be loaded.
              </p>
            ) : null}
          </DropdownMenuGroup>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            disabled={!state.viewQuery}
            onClick={() => setEditing({ name: active?.name ?? "" })}
          >
            <PlusIcon />
            Save current view…
          </DropdownMenuItem>
          {active ? (
            <>
              <DropdownMenuItem onClick={() => setEditing({ view: active, name: active.name })}>
                <PencilIcon />
                <span className="truncate">Rename “{active.name}”</span>
              </DropdownMenuItem>
              <DropdownMenuItem variant="destructive" onClick={() => void remove(active)}>
                <Trash2Icon />
                <span className="truncate">Delete “{active.name}”</span>
              </DropdownMenuItem>
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>

      <ResponsiveDialog open={editing !== null} onOpenChange={(next) => !next && setEditing(null)}>
        <ResponsiveDialogContent>
          <form
            className="contents"
            onSubmit={(event) => {
              event.preventDefault();
              const name = editing?.name.trim();
              if (name) store.mutate({ view: editing?.view, name });
            }}
          >
            <ResponsiveDialogHeader>
              <ResponsiveDialogTitle>
                {editing?.view ? "Rename the view" : "Save current view"}
              </ResponsiveDialogTitle>
              <ResponsiveDialogDescription>
                A view keeps the search, the filters, the sort order, and the group of this list.
                Only you can see it.
              </ResponsiveDialogDescription>
            </ResponsiveDialogHeader>
            <div className="space-y-2">
              <Label htmlFor="saved-view-name">Name</Label>
              <Input
                id="saved-view-name"
                value={editing?.name ?? ""}
                maxLength={80}
                onChange={(event) =>
                  setEditing((current) => current && { ...current, name: event.target.value })
                }
              />
            </div>
            <ResponsiveDialogFooter>
              <Button type="button" variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
              <Button type="submit" disabled={store.isPending || !editing?.name.trim()}>
                {store.isPending && <LoaderCircle className="animate-spin" />}
                Save
              </Button>
            </ResponsiveDialogFooter>
          </form>
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </>
  );
}
