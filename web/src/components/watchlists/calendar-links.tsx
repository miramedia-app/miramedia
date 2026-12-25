"use client";

import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarPlus, Copy, LoaderCircle, Plus, RefreshCw, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { confirmAction } from "@/components/confirm-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
} from "@/components/ui/responsive-dialog";
import {
  createMyCalendarLink,
  deleteMyCalendarLink,
  listMyCalendarLinks,
  rotateMyCalendarLink,
} from "@/lib/api/gen/endpoints/calendar/calendar";
import type { CalendarLinkCreated, CalendarLinkRead } from "@/lib/api/gen/models";
import { ApiError } from "@/lib/api/fetch";
import { copyToClipboard } from "@/lib/utils";

const QUERY_KEY = ["users", "me", "calendar-links"] as const;

function feedUrl(link: CalendarLinkCreated): string {
  const base = process.env.NEXT_PUBLIC_API_URL || window.location.origin;
  return new URL(link.feed_path, base).toString();
}

function linkFacts(link: CalendarLinkRead): string {
  const at = (value: string) => new Date(value).toLocaleString();
  const used = link.last_used_at ? `Last used ${at(link.last_used_at)}` : "Never used";
  if (!link.expires_at) return `${used} · No expiry`;
  const expired = new Date(link.expires_at) <= new Date();
  return `${used} · ${expired ? "Expired" : "Expires"} ${at(link.expires_at)}`;
}

function failed(action: string) {
  return (error: Error) =>
    toast.error(error instanceof ApiError ? error.message : `${action}. Load the list again.`);
}

export function CalendarLinks() {
  const [open, setOpen] = React.useState(false);
  // The secret lives only here. It goes away when the dialog closes.
  const [created, setCreated] = React.useState<CalendarLinkCreated | null>(null);
  return (
    <>
      <Button variant="outline" className="text-xs" onClick={() => setOpen(true)}>
        <CalendarPlus />
        Calendar link
      </Button>
      <ResponsiveDialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) setCreated(null);
        }}
      >
        <ResponsiveDialogContent className="max-w-[95vw] sm:max-w-xl">
          <ResponsiveDialogHeader>
            <ResponsiveDialogTitle>Calendar link</ResponsiveDialogTitle>
            <ResponsiveDialogDescription>
              Show your upcoming episodes and movies in a calendar app. Anyone who has a link can
              read this list, and the calendar provider stores the link. Keep it private.
            </ResponsiveDialogDescription>
          </ResponsiveDialogHeader>
          <CalendarLinksBody created={created} onCreated={setCreated} />
        </ResponsiveDialogContent>
      </ResponsiveDialog>
    </>
  );
}

function CalendarLinksBody({
  created,
  onCreated,
}: {
  created: CalendarLinkCreated | null;
  onCreated: (link: CalendarLinkCreated | null) => void;
}) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: QUERY_KEY });
  const [name, setName] = React.useState("");
  const [expires, setExpires] = React.useState("");
  const list = useQuery({
    queryKey: QUERY_KEY,
    queryFn: ({ signal }) => listMyCalendarLinks({ signal }),
  });
  const create = useMutation({
    mutationFn: () =>
      createMyCalendarLink({
        name: name.trim(),
        expires_at: expires ? new Date(expires).toISOString() : null,
      }),
    onSuccess: (link) => {
      onCreated(link);
      setName("");
      setExpires("");
    },
    onError: failed("The link was not created"),
    onSettled: refresh,
  });
  const rotate = useMutation({
    mutationFn: (link: CalendarLinkRead) => rotateMyCalendarLink(link.id),
    onSuccess: onCreated,
    onError: failed("The link was not changed"),
    onSettled: refresh,
  });
  const remove = useMutation({
    mutationFn: (link: CalendarLinkRead) => deleteMyCalendarLink(link.id),
    onSuccess: (_, link) => {
      if (created?.id === link.id) onCreated(null);
      toast.success(`Deleted "${link.name}"`);
    },
    onError: failed("The link was not deleted"),
    onSettled: refresh,
  });
  const busy = create.isPending || rotate.isPending || remove.isPending;

  async function askRotate(link: CalendarLinkRead) {
    const confirmed = await confirmAction({
      title: `Make a new link for "${link.name}"?`,
      description: "The old link stops at once. Add the new link to your calendar app again.",
      confirmLabel: "Make new link",
    });
    if (confirmed) rotate.mutate(link);
  }

  async function askRemove(link: CalendarLinkRead) {
    const confirmed = await confirmAction({
      title: `Delete the link "${link.name}"?`,
      description: "Calendar apps that use this link get no more updates.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (confirmed) remove.mutate(link);
  }

  return (
    <div className="min-w-0 space-y-5">
      {created ? (
        <Alert>
          <AlertTitle>Link for {created.name}</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>Copy it now. MiraMedia shows the full link one time.</p>
            <div className="flex w-full items-center gap-2">
              <Input
                readOnly
                aria-label="Link address"
                className="min-w-0 font-mono text-xs"
                value={feedUrl(created)}
                onFocus={(event) => event.target.select()}
              />
              <Button
                variant="outline"
                onClick={() =>
                  void copyToClipboard(feedUrl(created)).then(
                    () => toast.success("Copied to clipboard"),
                    () => toast.error("Clipboard access denied"),
                  )
                }
              >
                <Copy />
                Copy
              </Button>
            </div>
          </AlertDescription>
        </Alert>
      ) : null}

      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) create.mutate();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-2">
            <Label htmlFor="calendar-link-name">Name</Label>
            <Input
              id="calendar-link-name"
              value={name}
              maxLength={120}
              placeholder="e.g. Phone"
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="space-y-2">
            <Label htmlFor="calendar-link-expires">Expires (optional)</Label>
            <Input
              id="calendar-link-expires"
              type="datetime-local"
              value={expires}
              onChange={(event) => setExpires(event.target.value)}
            />
          </div>
        </div>
        <Button type="submit" disabled={busy || !name.trim()}>
          {create.isPending ? <LoaderCircle className="animate-spin" /> : <Plus />}
          New link
        </Button>
      </form>

      <section className="space-y-2">
        <h3 className="text-sm font-medium">Your links</h3>
        {list.isPending ? (
          <p className="text-sm text-muted-foreground">Loading your links…</p>
        ) : list.isError ? (
          <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-destructive">
            The links could not be loaded.
            <Button variant="outline" size="sm" onClick={() => void list.refetch()}>
              Retry
            </Button>
          </p>
        ) : list.data.length === 0 ? (
          <p className="text-sm text-muted-foreground">No calendar links yet.</p>
        ) : (
          <ul className="divide-y border-y">
            {list.data.map((link) => (
              <li key={link.id} className="flex items-center gap-2 py-2">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{link.name}</p>
                  <p className="text-xs text-muted-foreground">
                    <span className="font-mono">mmcal_…{link.preview}</span> · {linkFacts(link)}
                  </p>
                </div>
                <Button
                  variant="ghost"
                  size="icon"
                  disabled={busy}
                  aria-label={`Make a new link for ${link.name}`}
                  onClick={() => void askRotate(link)}
                >
                  <RefreshCw />
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  disabled={busy}
                  aria-label={`Delete the link ${link.name}`}
                  onClick={() => void askRemove(link)}
                >
                  <Trash2 />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
