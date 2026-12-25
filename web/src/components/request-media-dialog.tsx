"use client";

import * as React from "react";
import { LoaderCircle } from "lucide-react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import type { VariantProps } from "class-variance-authority";
import { Button, type buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogFooter,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
  ResponsiveDialogTrigger,
} from "@/components/ui/responsive-dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { apiErrorDetail } from "@/lib/api/error-detail";
import { createRequest, updateRequest } from "@/lib/api/gen/endpoints/requests/requests";
import type { MediaRequest } from "@/lib/api/gen/models";
import { parseSeasons, REQUEST_QUALITIES } from "@/lib/request-form";
import { REQUEST_NOTE_MAX_LENGTH } from "@/lib/request-limits";

type ButtonProps = VariantProps<typeof buttonVariants>;

function QualityAndNote({
  quality,
  setQuality,
  note,
  setNote,
}: {
  quality: string;
  setQuality: (value: string) => void;
  note: string;
  setNote: (value: string) => void;
}) {
  const id = React.useId();
  return (
    <>
      <div className="grid gap-2">
        <Label id={`${id}-quality`}>Preferred Quality</Label>
        <Select value={quality} onValueChange={setQuality}>
          <SelectTrigger aria-labelledby={`${id}-quality`}>
            <SelectValue>
              {REQUEST_QUALITIES.find((option) => option.value === quality)?.label}
            </SelectValue>
          </SelectTrigger>
          <SelectContent>
            {REQUEST_QUALITIES.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="grid gap-2">
        <Label htmlFor={`${id}-note`}>Note (optional)</Label>
        <Textarea
          id={`${id}-note`}
          value={note}
          maxLength={REQUEST_NOTE_MAX_LENGTH}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Any additional details..."
        />
      </div>
    </>
  );
}

function SubmitButton({
  busy,
  disabled = false,
  onClick,
  children,
}: {
  busy: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <ResponsiveDialogFooter>
      <Button onClick={onClick} disabled={busy || disabled}>
        {busy ? <LoaderCircle className="mr-2 h-4 w-4 animate-spin" /> : null}
        {children}
      </Button>
    </ResponsiveDialogFooter>
  );
}

const qualityNumber = (value: string) => (value === "default" ? null : Number(value));

export function RequestMediaDialog({
  mediaType,
  title,
  externalId,
  imdbId,
  metadataProvider = "",
  movieId,
  showId,
  variant = "default",
  size,
  className,
  children = "Request",
}: {
  mediaType: "movie" | "show";
  title: string;
  externalId: string;
  imdbId?: string;
  metadataProvider?: string;
  movieId?: string;
  showId?: string;
  variant?: ButtonProps["variant"];
  size?: ButtonProps["size"];
  className?: string;
  children?: React.ReactNode;
}) {
  const id = React.useId();
  const queryClient = useQueryClient();
  const [open, setOpen] = React.useState(false);
  const [busy, startSubmit] = React.useTransition();
  const [note, setNote] = React.useState("");
  const [quality, setQuality] = React.useState<string>("default");
  const [seasonText, setSeasonText] = React.useState("");
  const isShow = mediaType === "show";
  const seasons = isShow ? parseSeasons(seasonText) : [];

  function submit() {
    if (seasons === null) return;
    startSubmit(async () => {
      try {
        await createRequest({
          media_type: mediaType,
          title,
          external_id: externalId,
          imdb_id: imdbId ?? null,
          metadata_provider: metadataProvider,
          movie_id: movieId,
          show_id: showId,
          season_numbers: seasons,
          wanted_quality: qualityNumber(quality),
          note: note.trim() || null,
        });
      } catch (error) {
        toast.error(apiErrorDetail(error, "Failed to submit request"));
        return;
      }
      toast.success(`Request for "${title}" submitted`);
      setOpen(false);
      setNote("");
      setQuality("default");
      setSeasonText("");
      await queryClient.invalidateQueries({ queryKey: ["requests"] });
    });
  }

  return (
    <ResponsiveDialog open={open} onOpenChange={setOpen}>
      <ResponsiveDialogTrigger
        render={<Button variant={variant} size={size} className={className} />}
      >
        {children}
      </ResponsiveDialogTrigger>
      <ResponsiveDialogContent className="sm:max-w-[425px]">
        <ResponsiveDialogHeader>
          <ResponsiveDialogTitle>Request {isShow ? "Show" : "Movie"}</ResponsiveDialogTitle>
          <ResponsiveDialogDescription>
            Submit a request for <strong>{title}</strong>.
          </ResponsiveDialogDescription>
        </ResponsiveDialogHeader>
        <div className="grid gap-4 py-4">
          {isShow ? (
            <div className="grid gap-2">
              <Label htmlFor={`${id}-seasons`}>Seasons (optional)</Label>
              <Input
                id={`${id}-seasons`}
                value={seasonText}
                onChange={(e) => setSeasonText(e.target.value)}
                placeholder="All seasons"
                aria-invalid={seasons === null}
                aria-describedby={`${id}-seasons-help`}
              />
              <p
                id={`${id}-seasons-help`}
                className={
                  seasons === null ? "text-xs text-destructive" : "text-xs text-muted-foreground"
                }
              >
                Season numbers, for example 1, 3-5. Empty means all seasons.
              </p>
            </div>
          ) : null}
          <QualityAndNote quality={quality} setQuality={setQuality} note={note} setNote={setNote} />
        </div>
        <SubmitButton busy={busy} disabled={seasons === null} onClick={submit}>
          {busy ? "Submitting..." : "Submit Request"}
        </SubmitButton>
      </ResponsiveDialogContent>
    </ResponsiveDialog>
  );
}

/** Change the quality and the note of a request. Mount it with the request as the key. */
export function EditRequestDialog({
  request,
  onClose,
}: {
  request: MediaRequest;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [busy, startSave] = React.useTransition();
  const [note, setNote] = React.useState(request.note ?? "");
  const [quality, setQuality] = React.useState(String(request.wanted_quality ?? "default"));

  function save() {
    startSave(async () => {
      try {
        await updateRequest(request.id, {
          wanted_quality: qualityNumber(quality),
          note: note.trim() || null,
        });
      } catch (error) {
        toast.error(apiErrorDetail(error, "Failed to save request"));
        return;
      }
      toast.success("Request saved");
      onClose();
      await queryClient.invalidateQueries({ queryKey: ["requests"] });
    });
  }

  return (
    <ResponsiveDialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <ResponsiveDialogContent className="sm:max-w-[425px]">
        <ResponsiveDialogHeader>
          <ResponsiveDialogTitle>Edit Request</ResponsiveDialogTitle>
          <ResponsiveDialogDescription>
            Change the request for <strong>{request.title}</strong>.
          </ResponsiveDialogDescription>
        </ResponsiveDialogHeader>
        <div className="grid gap-4 py-4">
          <QualityAndNote quality={quality} setQuality={setQuality} note={note} setNote={setNote} />
        </div>
        <SubmitButton busy={busy} onClick={save}>
          {busy ? "Saving..." : "Save"}
        </SubmitButton>
      </ResponsiveDialogContent>
    </ResponsiveDialog>
  );
}
