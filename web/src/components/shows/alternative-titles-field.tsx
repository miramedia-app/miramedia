"use client";

import * as React from "react";
import { Plus, X } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { StatusPill } from "@/components/ui/status-pill";
import { ApiError } from "@/lib/api/fetch";
import { setAlternativeTitles } from "@/lib/api/gen/endpoints/shows/shows";
import { apiErrorDetail } from "@/lib/api/error-detail";
import type { PublicShow } from "@/lib/api/gen/models";

type Show = PublicShow;

const SAVE_FAILED = "Failed to update alternative titles";

export function AlternativeTitlesField({ show }: { show: Show }) {
  const queryClient = useQueryClient();
  const [titles, setTitles] = React.useState<string[]>(show.custom_alternative_titles ?? []);
  const [draft, setDraft] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const providerTitles = show.alternative_titles ?? [];

  async function save(next: string[]): Promise<boolean> {
    if (saving) return false;
    setSaving(true);
    try {
      try {
        const data = await setAlternativeTitles(show.id, { custom_alternative_titles: next });
        // The server drops duplicates and the show's own name.
        setTitles(data.custom_alternative_titles ?? []);
        toast.success("Alternative titles updated");
      } catch (err) {
        if (err instanceof ApiError) {
          toast.error(apiErrorDetail(err, SAVE_FAILED));
        } else {
          // The request may have reached the server; leave retrying to the user.
          toast.error(SAVE_FAILED);
        }
        return false;
      }
      try {
        await queryClient.invalidateQueries({ queryKey: ["show", show.id] });
      } catch {
        // The titles already saved. A failed refresh is a separate fault.
      }
      return true;
    } finally {
      setSaving(false);
    }
  }

  async function add() {
    const title = draft.trim();
    if (!title) return;
    if (await save([...titles, title])) setDraft("");
  }

  return (
    <div className="flex flex-col gap-2">
      <Label htmlFor="show-alternative-title">Alternative Titles</Label>
      {providerTitles.map((title) => (
        <div key={`provider:${title}`} className="flex min-w-0 items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-sm" title={title}>
            {title}
          </span>
          <StatusPill status="idle" label="Metadata" className="shrink-0" />
        </div>
      ))}
      {titles.map((title) => (
        <div key={`custom:${title}`} className="flex min-w-0 items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-sm" title={title}>
            {title}
          </span>
          <Button
            variant="ghost"
            size="icon-sm"
            className="shrink-0"
            onClick={() => void save(titles.filter((t) => t !== title))}
            disabled={saving}
            aria-label={`Remove ${title}`}
          >
            <X />
          </Button>
        </div>
      ))}
      <div className="flex min-w-0 gap-2">
        <Input
          id="show-alternative-title"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Add a title"
          maxLength={200}
          disabled={saving}
          className="min-w-0 flex-1"
          onKeyDown={(e) => {
            if (e.key === "Enter") void add();
          }}
        />
        <Button
          variant="outline"
          className="shrink-0 gap-1"
          onClick={() => void add()}
          disabled={saving || !draft.trim()}
        >
          <Plus className="h-3 w-3" />
          Add
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Other names that releases use for this show, for example a short name. Search uses them like
        the show name.
      </p>
    </div>
  );
}
