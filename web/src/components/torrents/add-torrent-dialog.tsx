"use client";

import * as React from "react";
import { toast } from "sonner";
import { useQueryClient } from "@tanstack/react-query";
import { Plus, Upload, Link as LinkIcon, LoaderCircle } from "lucide-react";
import {
  ResponsiveDialog,
  ResponsiveDialogContent,
  ResponsiveDialogDescription,
  ResponsiveDialogHeader,
  ResponsiveDialogTitle,
  ResponsiveDialogTrigger,
} from "@/components/ui/responsive-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { MetaPill, TypePill } from "@/components/ui/type-pill";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { addAMovie, searchForMovie } from "@/lib/api/gen/endpoints/movies/movies";
import { addAShow, searchMetadataProvidersForAShow } from "@/lib/api/gen/endpoints/shows/shows";
import {
  manualDownload,
  manualParse,
  reviewFlaggedDownload,
} from "@/lib/api/gen/endpoints/torrents/torrents";
import type {
  ManualParseCandidate,
  ManualParseResponse,
  MetaDataProviderSearchResult,
  Movie,
  Show,
} from "@/lib/api/gen/models";
import { getTorrentQualityString, qualityToNumber } from "@/lib/utils";
import { MatchConfidencePill } from "@/components/match-confidence-pill";
import { useFeatures } from "@/components/providers/features-provider";
import { confirmFlaggedTitle } from "@/components/torrents/confirm-flagged-title";
import { FilePathSuffixSelector } from "@/components/torrents/file-path-suffix-selector";

type SearchResult = MetaDataProviderSearchResult;
type Quality = "uhd" | "fullhd" | "hd" | "sd" | "unknown";

type Step = "input" | "review" | "add-new";

export function AddTorrentDialog() {
  const queryClient = useQueryClient();
  const { usenet } = useFeatures();
  const fileKinds = usenet ? ".torrent or .nzb" : ".torrent";
  const [open, setOpen] = React.useState(false);
  const [step, setStep] = React.useState<Step>("input");
  const [isLoading, setIsLoading] = React.useState(false);
  const [magnetLink, setMagnetLink] = React.useState("");
  const [torrentFile, setTorrentFile] = React.useState<File | null>(null);
  const [parseResult, setParseResult] = React.useState<ManualParseResponse | null>(null);
  const [selectedCandidate, setSelectedCandidate] = React.useState<ManualParseCandidate | null>(
    null,
  );
  const [variant, setVariant] = React.useState("");
  const [quality, setQuality] = React.useState<Quality>("unknown");
  const [downloadError, setDownloadError] = React.useState<string | null>(null);
  const downloadPendingRef = React.useRef(false);
  // `reset` starts a new session: a request of an earlier one changes nothing here.
  const sessionRef = React.useRef(0);
  React.useEffect(
    () => () => {
      sessionRef.current += 1;
    },
    [],
  );

  const [newMediaType, setNewMediaType] = React.useState<"show" | "movie">("show");
  const [newMediaQuery, setNewMediaQuery] = React.useState("");
  const [newMediaProvider, setNewMediaProvider] = React.useState<"native" | "tmdb" | "tvdb">(
    "native",
  );
  const [newMediaResults, setNewMediaResults] = React.useState<SearchResult[]>([]);
  const [newMediaSearching, setNewMediaSearching] = React.useState(false);
  const [addingExternalId, setAddingExternalId] = React.useState<string | null>(null);

  function reset() {
    sessionRef.current += 1;
    downloadPendingRef.current = false;
    setNewMediaSearching(false);
    setStep("input");
    setIsLoading(false);
    setMagnetLink("");
    setTorrentFile(null);
    setParseResult(null);
    setSelectedCandidate(null);
    setVariant("");
    setQuality("unknown");
    setDownloadError(null);
    setNewMediaQuery("");
    setNewMediaResults([]);
    setAddingExternalId(null);
  }

  async function searchNewMedia(query?: string) {
    const q = (query ?? newMediaQuery).trim();
    if (!q) return;
    const session = sessionRef.current;
    setNewMediaSearching(true);
    try {
      // The search endpoints take only `query`; they search every enabled
      // provider in precedence order, so the provider picker does not apply.
      const results =
        newMediaType === "show"
          ? await searchMetadataProvidersForAShow({ query: q })
          : await searchForMovie({ query: q });
      if (sessionRef.current === session) setNewMediaResults(results);
    } catch (e) {
      if (sessionRef.current !== session) return;
      const msg = e instanceof Error ? e.message : "unknown error";
      toast.error(`Metadata search failed: ${msg}`);
    } finally {
      if (sessionRef.current === session) setNewMediaSearching(false);
    }
  }

  async function addNewMedia(result: SearchResult) {
    const session = sessionRef.current;
    setAddingExternalId(result.external_id);
    try {
      // A title that is not tracked yet comes back as a queued ack (no `id`).
      const data =
        newMediaType === "show"
          ? await addAShow({ show_id: result.external_id, metadata_provider: newMediaProvider })
          : await addAMovie({ movie_id: result.external_id, metadata_provider: newMediaProvider });
      if (!("id" in data)) {
        toast.info(
          `${newMediaType === "show" ? "Show" : "Movie"} queued. Wait a moment, then re-open this dialog to attach the torrent.`,
        );
        return;
      }
      const candidate: ManualParseCandidate = {
        media_type: newMediaType,
        media_id: data.id,
        media_name: data.name,
        media_year: data.year,
        confidence: 1,
        breakdown: null,
      };
      // Batch the three setState calls so the dialog doesn't re-render
      // twice between candidate selection, parse update, and step change.
      toast.success(`${newMediaType === "show" ? "Show" : "Movie"} "${data.name}" added.`);
      if (sessionRef.current !== session) return;
      React.startTransition(() => {
        setSelectedCandidate(candidate);
        setParseResult((prev) =>
          prev ? { ...prev, candidates: [candidate, ...prev.candidates] } : prev,
        );
        setStep("review");
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : "unknown";
      toast.error(`Failed to add ${newMediaType}: ${msg}`);
    } finally {
      if (sessionRef.current === session) setAddingExternalId(null);
    }
  }

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    setTorrentFile(e.target.files?.[0] ?? null);
  }

  async function handleParse() {
    if (!magnetLink && !torrentFile) {
      toast.error("Please provide a magnet link or a file.");
      return;
    }
    const session = sessionRef.current;
    setIsLoading(true);
    setDownloadError(null);
    try {
      const parsed = await manualParse({
        ...(magnetLink ? { magnet_link: magnetLink } : {}),
        ...(torrentFile
          ? { [/\.nzb$/i.test(torrentFile.name) ? "nzb_file" : "torrent_file"]: torrentFile }
          : {}),
      });
      if (sessionRef.current !== session) return;
      setParseResult(parsed);
      setSelectedCandidate(parsed.candidates[0] ?? null);
      setStep("review");
      toast.success("Release parsed successfully!");
    } catch (e) {
      if (sessionRef.current !== session) return;
      const msg = e instanceof Error ? e.message : "unknown error";
      toast.error(`Failed to parse: ${msg}`);
    } finally {
      if (sessionRef.current === session) setIsLoading(false);
    }
  }

  async function handleDownload() {
    if (downloadPendingRef.current) return;
    if (!parseResult || !selectedCandidate) {
      toast.error("Please select a media item to link this torrent to.");
      return;
    }
    const session = sessionRef.current;
    downloadPendingRef.current = true;
    setIsLoading(true);
    setDownloadError(null);
    try {
      const selection = {
        download_token: parseResult.download_token,
        media_type: selectedCandidate.media_type as "show" | "movie",
        media_id: selectedCandidate.media_id,
        variant: variant || "",
        quality_override: quality !== "unknown" ? qualityToNumber(quality) : null,
      };
      let reviewId: string | undefined;
      if (parseResult.flagged_title) {
        const review = await reviewFlaggedDownload(selection);
        if (
          sessionRef.current !== session ||
          !(await confirmFlaggedTitle()) ||
          sessionRef.current !== session
        )
          return;
        reviewId = review.review_id;
      }
      await manualDownload({
        ...selection,
        allow_flagged_title: parseResult.flagged_title,
        review_id: reviewId,
      });
      toast.success("Torrent download started!");
      if (sessionRef.current === session) {
        setOpen(false);
        reset();
      }
      await queryClient.invalidateQueries({ queryKey: ["torrents"] });
    } catch (e) {
      const detail = e instanceof Error && e.message.trim() ? e.message : "request failed";
      const message = `Download failed: ${detail}`;
      if (sessionRef.current === session) setDownloadError(message);
      toast.error(message);
    } finally {
      if (sessionRef.current === session) {
        downloadPendingRef.current = false;
        setIsLoading(false);
      }
    }
  }

  // Memoize the synthetic media object so FilePathSuffixSelector and any
  // downstream React.memo can short-circuit when other state changes.
  const stubMediaForSelected = React.useMemo<Show | Movie | null>(() => {
    if (!selectedCandidate) return null;
    const c = selectedCandidate;
    const base = {
      id: c.media_id,
      name: c.media_name,
      year: c.media_year ?? null,
      overview: "",
      external_id: "",
      metadata_provider: "native",
      skipped: false,
      prune_exempt: false,
      library: "Default",
      continuous_download: null,
      original_language: null,
      imdb_id: null,
      vote_average: null,
      content_rating: null,
      genres: null,
      cast: null,
      preferred_quality: null,
      preferred_codec: null,
      subtitle_languages: null,
      last_metadata_check: null,
      metadata_failure_backoff_until: null,
      auto_download_backoff_until: null,
      quality_upgrades: null,
      upgrade_until_quality: null,
      quality_upgrade_checked_at: null,
    };
    if (c.media_type === "show") {
      return {
        ...base,
        ended: false,
        prune_exempt: null,
        alternative_titles: null,
        custom_alternative_titles: null,
        wanted_episode_count: 0,
        downloaded_episode_count: 0,
        list_progress_status: "none",
        seasons: [],
      } satisfies Show;
    }
    return {
      ...base,
      release_date: null,
      runtime: null,
      downloaded: false,
    } satisfies Movie;
  }, [selectedCandidate]);

  return (
    <ResponsiveDialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) reset();
      }}
    >
      <ResponsiveDialogTrigger
        render={
          <Button
            variant="default"
            size="default"
            className="gap-1 text-xs"
            data-testid="add-torrent-trigger"
          />
        }
      >
        <Plus className="h-4 w-4" />
        Add Torrent
      </ResponsiveDialogTrigger>
      <ResponsiveDialogContent className="max-h-[90vh] w-fit max-w-[95vw] overflow-y-auto sm:max-w-[80vw] sm:min-w-[600px]">
        <ResponsiveDialogHeader>
          <ResponsiveDialogTitle>
            {step === "input" ? "Add Torrent" : "Review & Download"}
          </ResponsiveDialogTitle>
          <ResponsiveDialogDescription>
            {step === "input"
              ? `Paste a magnet link or upload a ${fileKinds} file to start a download manually.`
              : "Review the parsed torrent and assign it to a media item."}
          </ResponsiveDialogDescription>
        </ResponsiveDialogHeader>

        {step === "input" && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="magnet-link" className="flex items-center gap-2">
                <LinkIcon size={16} />
                Magnet Link
              </Label>
              <Textarea
                id="magnet-link"
                value={magnetLink}
                onChange={(e) => setMagnetLink(e.target.value)}
                placeholder="magnet:?xt=urn:btih:..."
                rows={3}
                className="font-mono text-sm"
              />
            </div>

            <div className="flex items-center gap-4">
              <div className="h-px flex-1 bg-border" />
              <span className="text-sm text-muted-foreground">OR</span>
              <div className="h-px flex-1 bg-border" />
            </div>

            <div className="flex flex-col gap-2">
              <Label htmlFor="torrent-file" className="flex items-center gap-2">
                <Upload size={16} />
                {fileKinds} File
              </Label>
              <Input
                id="torrent-file"
                type="file"
                accept={usenet ? ".torrent,.nzb" : ".torrent"}
                onChange={handleFileChange}
              />
              {torrentFile && (
                <p className="text-sm text-muted-foreground">Selected: {torrentFile.name}</p>
              )}
            </div>

            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button
                data-testid="parse-torrent-submit"
                onClick={handleParse}
                disabled={isLoading || (!magnetLink && !torrentFile)}
              >
                {isLoading && <LoaderCircle className="mr-2 animate-spin" size={16} />}
                Parse
              </Button>
            </div>
          </div>
        )}

        {step === "review" && parseResult && (
          <fieldset disabled={isLoading} className="flex min-w-0 flex-col gap-4">
            <div className="rounded-md border p-4">
              <h3 className="mb-2 font-semibold">Parsed Information</h3>
              <div className="grid grid-cols-2 gap-2 text-sm">
                <span className="text-muted-foreground">Title:</span>
                <span className="font-medium">{parseResult.title}</span>
                <span className="text-muted-foreground">Quality:</span>
                <span>
                  <MetaPill className="font-mono">
                    {getTorrentQualityString(parseResult.quality)}
                  </MetaPill>
                </span>
                {parseResult.seasons.length > 0 && (
                  <>
                    <span className="text-muted-foreground">Seasons:</span>
                    <span>
                      {parseResult.seasons.map((s) => `S${String(s).padStart(2, "0")}`).join(", ")}
                    </span>
                  </>
                )}
                {parseResult.episodes.length > 0 && (
                  <>
                    <span className="text-muted-foreground">Episodes:</span>
                    <span>
                      {parseResult.episodes.map((e) => `E${String(e).padStart(2, "0")}`).join(", ")}
                    </span>
                  </>
                )}
              </div>
            </div>

            <div>
              <h3 className="mb-2 font-semibold">Assign to Media</h3>
              {parseResult.candidates.length > 0 ? (
                <div className="max-h-[200px] overflow-y-auto rounded-md border">
                  <ul className="divide-y sm:hidden">
                    {parseResult.candidates.map((c) => {
                      const selected = selectedCandidate?.media_id === c.media_id;
                      return (
                        <li key={c.media_id}>
                          <button
                            type="button"
                            aria-pressed={selected}
                            onClick={() => setSelectedCandidate(c)}
                            className={`flex min-h-11 w-full flex-col gap-1 px-3 py-2 text-left ${
                              selected ? "bg-muted" : ""
                            }`}
                          >
                            <span className="flex items-center gap-2">
                              <TypePill>{c.media_type === "show" ? "Show" : "Movie"}</TypePill>
                              <span className="min-w-0 flex-1 truncate font-medium">
                                {c.media_name}
                              </span>
                              <span className="text-muted-foreground">{c.media_year ?? "-"}</span>
                            </span>
                            <MatchConfidencePill
                              confidence={c.confidence}
                              breakdown={c.breakdown}
                            />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                  <Table className="max-sm:hidden">
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-[40px]"></TableHead>
                        <TableHead>Type</TableHead>
                        <TableHead>Name</TableHead>
                        <TableHead>Year</TableHead>
                        <TableHead>Confidence</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {parseResult.candidates.map((c) => (
                        <TableRow
                          key={c.media_id}
                          className={
                            selectedCandidate?.media_id === c.media_id
                              ? "cursor-pointer bg-muted"
                              : "cursor-pointer"
                          }
                          onClick={() => {
                            if (!isLoading) setSelectedCandidate(c);
                          }}
                        >
                          <TableCell>
                            <input
                              type="radio"
                              name="candidate"
                              checked={selectedCandidate?.media_id === c.media_id}
                              onChange={() => setSelectedCandidate(c)}
                            />
                          </TableCell>
                          <TableCell>
                            <TypePill>{c.media_type === "show" ? "Show" : "Movie"}</TypePill>
                          </TableCell>
                          <TableCell className="font-medium">{c.media_name}</TableCell>
                          <TableCell>{c.media_year ?? "-"}</TableCell>
                          <TableCell>
                            <MatchConfidencePill
                              confidence={c.confidence}
                              breakdown={c.breakdown}
                            />
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">
                  No matching media found in your library.
                </p>
              )}

              <Button
                variant="link"
                className="mt-1 self-start px-0"
                onClick={() => {
                  const q = parseResult?.title ?? "";
                  setNewMediaQuery(q);
                  setStep("add-new");
                  if (q) void searchNewMedia(q);
                }}
              >
                {parseResult.seasons.length > 0 ? "Find show" : "Find movie"}
              </Button>
            </div>

            {selectedCandidate && stubMediaForSelected && (
              <FilePathSuffixSelector
                quality={quality}
                onQualityChange={setQuality}
                variant={variant}
                onVariantChange={setVariant}
                media={stubMediaForSelected}
                mediaType={selectedCandidate.media_type as "show" | "movie"}
              />
            )}

            {downloadError && (
              <div className="text-center text-sm text-destructive">{downloadError}</div>
            )}

            <div className="flex justify-between gap-2">
              <Button variant="secondary" onClick={() => setStep("input")}>
                Back
              </Button>
              <Button
                data-testid="download-torrent-submit"
                onClick={handleDownload}
                disabled={isLoading || !selectedCandidate}
              >
                {isLoading && <LoaderCircle className="mr-2 animate-spin" size={16} />}
                Download
              </Button>
            </div>
          </fieldset>
        )}

        {step === "add-new" && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <Select
                  value={newMediaType}
                  onValueChange={(v) => setNewMediaType(v as "show" | "movie")}
                >
                  <SelectTrigger className="w-[120px]">
                    <SelectValue>{newMediaType === "show" ? "Show" : "Movie"}</SelectValue>
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="show">Show</SelectItem>
                    <SelectItem value="movie">Movie</SelectItem>
                  </SelectContent>
                </Select>
                <Select
                  value={newMediaProvider}
                  onValueChange={(v) => setNewMediaProvider(v as "native" | "tmdb" | "tvdb")}
                >
                  <SelectTrigger className="w-[120px]">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="native">native</SelectItem>
                    <SelectItem value="tmdb">tmdb</SelectItem>
                    <SelectItem value="tvdb">tvdb</SelectItem>
                  </SelectContent>
                </Select>
                <Input
                  type="text"
                  value={newMediaQuery}
                  onChange={(e) => setNewMediaQuery(e.target.value)}
                  placeholder="Search query"
                  className="min-w-40 flex-1"
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void searchNewMedia();
                  }}
                />
                <Button onClick={() => void searchNewMedia()} disabled={newMediaSearching}>
                  {newMediaSearching ? (
                    <LoaderCircle className="animate-spin" size={16} />
                  ) : (
                    "Search"
                  )}
                </Button>
              </div>
            </div>

            {newMediaResults.length > 0 ? (
              <div className="max-h-[300px] overflow-y-auto rounded-md border">
                <ul className="divide-y sm:hidden">
                  {newMediaResults.map((r) => (
                    <li key={r.external_id} className="flex items-center gap-2 px-3 py-2">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{r.name}</span>
                        <span className="text-muted-foreground">{r.year ?? "—"}</span>
                      </span>
                      <Button
                        size="sm"
                        className="min-h-11 shrink-0"
                        disabled={addingExternalId !== null}
                        onClick={() => void addNewMedia(r)}
                      >
                        {addingExternalId === r.external_id ? (
                          <LoaderCircle className="animate-spin" size={14} />
                        ) : (
                          "Add & select"
                        )}
                      </Button>
                    </li>
                  ))}
                </ul>
                <Table className="max-sm:hidden">
                  <TableHeader>
                    <TableRow>
                      <TableHead>Name</TableHead>
                      <TableHead>Year</TableHead>
                      <TableHead className="text-right">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {newMediaResults.map((r) => (
                      <TableRow key={r.external_id}>
                        <TableCell className="font-medium">{r.name}</TableCell>
                        <TableCell>{r.year ?? "—"}</TableCell>
                        <TableCell className="text-right">
                          <Button
                            size="sm"
                            disabled={addingExternalId !== null}
                            onClick={() => void addNewMedia(r)}
                          >
                            {addingExternalId === r.external_id ? (
                              <LoaderCircle className="animate-spin" size={14} />
                            ) : (
                              "Add & select"
                            )}
                          </Button>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : !newMediaSearching ? (
              <p className="text-sm text-muted-foreground">
                Enter a search query and click Search.
              </p>
            ) : null}

            <div className="flex justify-start">
              <Button variant="secondary" onClick={() => setStep("review")}>
                Back
              </Button>
            </div>
          </div>
        )}
      </ResponsiveDialogContent>
    </ResponsiveDialog>
  );
}
