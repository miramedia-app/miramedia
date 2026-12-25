"use client";

import * as React from "react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import type {
  EncodePreviewHeader,
  EncodePreviewItemsPage,
  PreflightItem,
  PreflightProbe,
  PreflightTrackChanges,
} from "@/lib/api/gen/models";

export const ENCODE_PREVIEW_PAGE_SIZE = 50;
export const ENCODE_PREVIEW_PANEL_TITLE_ID = "encode-preview-panel-title";
export const ENCODE_PREVIEW_ITEMS_HEADING_ID = "encode-preview-items-heading";
export const ENCODE_PREVIEW_EXPIRED_ID = "encode-preview-expired";

const PREVIEW_CAVEAT_LABELS: Record<string, string> = {
  may_be_stale: "Report may be stale relative to live library state.",
  embedded_subtitles_unknown: "Embedded subtitles are unknown for evaluated files.",
  audio_channels_unknown: "Audio channel layout is unknown.",
  hardlink_not_detected: "Hard links were not detected.",
  embedded_subtitles_not_preserved: "Embedded subtitles are not preserved by encode policy.",
  filename_derived: "Some probe facts came from the filename.",
};

const MISMATCH_LABELS: Record<NonNullable<PreflightItem["mismatch_reason"]>, string> = {
  codec: "video codec",
  audio: "audio codec",
  container: "container",
  height: "height",
};

const FALLBACK_FOCUS_IDS = [
  ENCODE_PREVIEW_ITEMS_HEADING_ID,
  ENCODE_PREVIEW_EXPIRED_ID,
  ENCODE_PREVIEW_PANEL_TITLE_ID,
] as const;

export type EncodePreviewDecisionListProps = {
  previewId: string | null;
  offset: number;
  page: EncodePreviewItemsPage | null;
  header: EncodePreviewHeader | null;
  itemsError: boolean;
  storageUnavailable: boolean;
};

type DecisionSelection = {
  previewId: string;
  offset: number;
  kind: PreflightItem["kind"];
  fileId: string;
};

export function formatPreviewInstant(iso: string): string {
  return new Date(iso).toLocaleString();
}

export function previewCaveatLabel(token: string): string {
  return PREVIEW_CAVEAT_LABELS[token] ?? token;
}

function decisionKey(kind: string, fileId: string): string {
  return `${kind}:${fileId}`;
}

function pageMatchesRequest(
  page: EncodePreviewItemsPage | null,
  previewId: string | null,
  offset: number,
): page is EncodePreviewItemsPage {
  return (
    previewId !== null &&
    page !== null &&
    page.preview_id === previewId &&
    page.offset === offset &&
    page.limit === ENCODE_PREVIEW_PAGE_SIZE
  );
}

function canRenderRows(props: EncodePreviewDecisionListProps): boolean {
  if (props.storageUnavailable || props.itemsError) return false;
  if (props.header == null || props.previewId == null) return false;
  if (props.header.wrapper_status === "expired") return false;
  if (props.header.preview_id !== props.previewId) return false;
  return pageMatchesRequest(props.page, props.previewId, props.offset);
}

function isCurrentSelection(
  selection: DecisionSelection | null,
  props: EncodePreviewDecisionListProps,
): selection is DecisionSelection {
  if (selection == null || !canRenderRows(props) || props.page == null) return false;
  if (selection.previewId !== props.previewId || selection.offset !== props.offset) return false;
  return props.page.items.some(
    (item) => item.kind === selection.kind && item.file_id === selection.fileId,
  );
}

function focusAfterDismiss(previous: DecisionSelection) {
  const key = decisionKey(previous.kind, previous.fileId);
  const triggers = document.querySelectorAll<HTMLElement>("[data-decision-trigger]");
  for (const trigger of triggers) {
    if (trigger.getAttribute("data-decision-trigger") === key) {
      trigger.focus();
      return;
    }
  }
  for (const id of FALLBACK_FOCUS_IDS) {
    const node = document.getElementById(id);
    if (node) {
      node.focus();
      return;
    }
  }
}

function sourceQualification(source: PreflightProbe["source"]): string {
  if (source === "mediainfo") return "From media info.";
  if (source === "filename") return "From the filename. This is not a media probe.";
  return "Probe source unknown.";
}

function probeChildValue(
  probed: PreflightProbe | null | undefined,
  value: string | number | null | undefined,
): string {
  if (probed == null) return "not recorded";
  if (value == null) return `Unknown. ${sourceQualification(probed.source)}`;
  return `${value}. ${sourceQualification(probed.source)}`;
}

function hdrValue(probed: PreflightProbe | null | undefined): string {
  if (probed == null) return "not recorded";
  const answer = probed.hdr ? "yes" : "no";
  return `${answer}. ${sourceQualification(probed.source)}`;
}

function probeSourceValue(probed: PreflightProbe | null | undefined): string {
  if (probed == null) return "not recorded";
  return `${probed.source}. ${sourceQualification(probed.source)}`;
}

function sourceSizeValue(size: number | null | undefined): string {
  if (size == null) return "unknown";
  return `${size} bytes`;
}

function hardlinkValue(count: number | null | undefined): string {
  if (count == null) return "unknown";
  if (count <= 1) return "1. The library name is the only name of this file.";
  return `${count}. A replacement does not free this space while another name keeps the file.`;
}

function subtitleCountValue(count: number | null | undefined): string {
  if (count == null) return "unknown";
  return String(count);
}

function subtitleEffectSentence(count: number | null | undefined): string {
  const effect = "An encode would not keep embedded subtitle streams.";
  if (count == null) return `${effect} This does not mean those streams are absent.`;
  if (count === 0) return "This file has no embedded subtitle streams to lose.";
  return `${effect} This file would lose ${count}.`;
}

function dispositionSentence(disposition: PreflightItem["disposition"]): string {
  switch (disposition) {
    case "matches":
      return "Matches the frozen policy. No encode effect is recorded.";
    case "skipped_hdr":
      return "Skipped because the stored probe reports HDR and the frozen policy does not re-encode HDR. Mismatch reason is not recorded.";
    case "would_encode":
      return "The frozen policy would encode this file. This row is not an encode job.";
    case "probe_failed":
      return "ffprobe could not read this file. MiraMedia does not encode it.";
    case "source_missing":
      return "No regular source file was available. No path is recorded.";
  }
}

function mismatchValue(reason: PreflightItem["mismatch_reason"] | null | undefined): string {
  if (reason == null) return "not recorded";
  return MISMATCH_LABELS[reason];
}

function errorClassValue(errorClass: string | null | undefined): string {
  if (errorClass == null) return "not recorded";
  return `${errorClass}. This is the exception class name, not the error text.`;
}

function audioEffectSentence(audio: PreflightTrackChanges["audio"]): string {
  if (audio === "reencode_all_mapped_audio_to_aac_stereo") {
    return "Re-encode every mapped audio stream to stereo AAC. This is not a count of audio streams.";
  }
  return "Copy every mapped audio stream. This is not a count of audio streams.";
}

function downscaleSentence(downscale: boolean, height: number | null | undefined): string {
  if (downscale) return "Downscale: yes.";
  if (typeof height === "number") return "Downscale: no.";
  return "Downscale: no. Height is unknown, so this is not a claim that the picture is within the frozen max height.";
}

function itemCaveatText(token: string): string {
  const label = previewCaveatLabel(token);
  if (token === "embedded_subtitles_unknown") {
    return `${label} Unknown does not mean absent.`;
  }
  if (token === "hardlink_not_detected") {
    return `${label} Not detected does not mean absent.`;
  }
  return label;
}

function Fact({
  term,
  value,
  breakAll = false,
}: {
  term: string;
  value: string;
  breakAll?: boolean;
}) {
  return (
    <div>
      <dt className="inline text-muted-foreground">{term}: </dt>
      <dd className={breakAll ? "inline break-all" : "inline"}>{value}</dd>
    </div>
  );
}

function FrozenPolicyGroup({ header }: { header: EncodePreviewHeader }) {
  const policy = header.policy;
  const reportCaveats = header.caveats.filter(
    (token) => token === "may_be_stale" || token === "embedded_subtitles_not_preserved",
  );
  return (
    <section className="space-y-2">
      <h4 className="font-semibold">Frozen policy</h4>
      {header.started_at ? (
        <p>
          This preview used encode settings and library state from{" "}
          {formatPreviewInstant(header.started_at)}. Changes after that time can make this report
          inaccurate. This preview does not detect those changes exactly.
        </p>
      ) : null}
      {policy ? (
        <>
          <dl className="space-y-1">
            <Fact term="Target video codec" value={policy.target_video_codec} />
            <Fact term="Target audio codec" value={policy.target_audio_codec} />
            <Fact term="Target container" value={policy.target_container} />
            <Fact term="Max height" value={String(policy.max_height)} />
            <Fact term="Re-encode HDR" value={String(policy.reencode_hdr)} />
            <Fact term="Replace only if smaller" value={String(policy.replace_only_if_smaller)} />
          </dl>
          <p>This view does not calculate an output size or a saving.</p>
        </>
      ) : (
        <p>Frozen policy: not recorded on this header.</p>
      )}
      {reportCaveats.length > 0 ? (
        <ul className="list-disc pl-5">
          {reportCaveats.map((token) => (
            <li key={token}>{previewCaveatLabel(token)}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function ObservedSourceGroup({ item }: { item: PreflightItem }) {
  const probed = item.probed;
  return (
    <section className="space-y-2">
      <h4 className="font-semibold">Observed source</h4>
      <dl className="space-y-1">
        <Fact term="Kind" value={item.kind} />
        <Fact term="File id" value={item.file_id} breakAll />
        <Fact term="Source size" value={sourceSizeValue(item.source_size_bytes)} />
        <Fact term="Hard links" value={hardlinkValue(item.hardlink_count)} />
        {probed == null ? <Fact term="Probe" value="not recorded" /> : null}
        <Fact term="Video codec" value={probeChildValue(probed, probed?.video_codec)} />
        <Fact term="Audio codec" value={probeChildValue(probed, probed?.audio_codec)} />
        <Fact term="Container" value={probeChildValue(probed, probed?.container)} />
        <Fact term="Height" value={probeChildValue(probed, probed?.height)} />
        <Fact term="HDR" value={hdrValue(probed)} />
        <Fact term="Embedded subtitles" value={subtitleCountValue(item.embedded_subtitles)} />
        <Fact term="Probe source" value={probeSourceValue(probed)} />
        {item.caveats.length === 0 ? <Fact term="Caveats" value="none recorded" /> : null}
      </dl>
      {item.caveats.length > 0 ? (
        <div>
          <p className="text-muted-foreground">Caveats:</p>
          <ul className="list-disc pl-5">
            {item.caveats.map((token) => (
              <li key={token}>{itemCaveatText(token)}</li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

function ExpectedEffectsGroup({ item }: { item: PreflightItem }) {
  const changes = item.track_changes;
  return (
    <section className="space-y-2">
      <h4 className="font-semibold">Expected effects</h4>
      <p>{dispositionSentence(item.disposition)}</p>
      <dl className="space-y-1">
        <Fact term="Mismatch reason" value={mismatchValue(item.mismatch_reason)} />
        {changes == null ? <Fact term="Expected track changes" value="not recorded" /> : null}
        <Fact
          term="Expected video codec"
          value={changes == null ? "not recorded" : changes.video_codec}
        />
        <Fact
          term="Expected container"
          value={changes == null ? "not recorded" : changes.container}
        />
        {changes == null ? (
          <>
            <Fact term="Downscale" value="not recorded" />
            <Fact term="Audio effect" value="not recorded" />
            <Fact term="Embedded subtitles preserved" value="not recorded" />
          </>
        ) : null}
        <Fact term="Error class" value={errorClassValue(item.error_class)} />
      </dl>
      {changes ? (
        <>
          <p>{downscaleSentence(changes.downscale, item.probed?.height)}</p>
          <p>{audioEffectSentence(changes.audio)}</p>
          <p>
            Embedded subtitles preserved: false. {subtitleEffectSentence(item.embedded_subtitles)}
          </p>
        </>
      ) : null}
    </section>
  );
}

function DecisionFacts({ item, header }: { item: PreflightItem; header: EncodePreviewHeader }) {
  return (
    <div className="space-y-3">
      <FrozenPolicyGroup header={header} />
      <ObservedSourceGroup item={item} />
      <ExpectedEffectsGroup item={item} />
    </div>
  );
}

function DecisionRow({
  item,
  header,
  open,
  onOpenChange,
}: {
  item: PreflightItem;
  header: EncodePreviewHeader;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const label = open ? "Hide" : "Show";
  return (
    <Collapsible
      open={open}
      onOpenChange={onOpenChange}
      className="rounded-md border p-3 text-sm"
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !open) return;
        event.preventDefault();
        event.stopPropagation();
        onOpenChange(false);
      }}
    >
      <p className="font-medium break-all">
        {item.kind} · {item.file_id}
      </p>
      <p className="text-muted-foreground">Disposition: {item.disposition}</p>
      {item.caveats.length > 0 ? (
        <ul className="mt-2 list-disc pl-5 text-xs text-muted-foreground">
          {item.caveats.map((token) => (
            <li key={token}>{previewCaveatLabel(token)}</li>
          ))}
        </ul>
      ) : null}
      <CollapsibleTrigger
        className="mt-2 inline-flex items-center justify-center rounded-lg border border-border px-2.5 py-1.5 text-left font-medium coarse:min-h-11"
        aria-label={`${label} decision details for ${item.kind} ${item.file_id}`}
        data-decision-trigger={decisionKey(item.kind, item.file_id)}
      >
        {label} decision details
      </CollapsibleTrigger>
      <CollapsibleContent className="mt-3">
        {open ? <DecisionFacts item={item} header={header} /> : null}
      </CollapsibleContent>
    </Collapsible>
  );
}

export function EncodePreviewDecisionList(props: EncodePreviewDecisionListProps) {
  const [selection, setSelection] = React.useState<DecisionSelection | null>(null);
  const selectionIsCurrent = isCurrentSelection(selection, props);
  // Drop an identity that does not match this report before paint.
  // https://react.dev/learn/you-might-not-need-an-effect#adjusting-some-state-when-a-prop-changes
  if (selection !== null && !selectionIsCurrent) {
    setSelection(null);
  }
  const activeSelection = selectionIsCurrent ? selection : null;
  const previousSelection = React.useRef<DecisionSelection | null>(null);

  React.useLayoutEffect(() => {
    const previous = previousSelection.current;
    previousSelection.current = activeSelection;
    if (previous !== null && activeSelection === null) {
      focusAfterDismiss(previous);
    }
  }, [activeSelection]);

  if (
    !canRenderRows(props) ||
    props.page == null ||
    props.header == null ||
    props.previewId == null
  ) {
    return null;
  }

  const page = props.page;
  const header = props.header;
  const previewId = props.previewId;

  return (
    <div className="min-w-0 space-y-2">
      {page.items.map((item) => {
        const open = activeSelection?.kind === item.kind && activeSelection.fileId === item.file_id;
        return (
          <DecisionRow
            key={decisionKey(item.kind, item.file_id)}
            item={item}
            header={header}
            open={open}
            onOpenChange={(next) => {
              if (!next) {
                setSelection(null);
                return;
              }
              setSelection({
                previewId,
                offset: props.offset,
                kind: item.kind,
                fileId: item.file_id,
              });
            }}
          />
        );
      })}
    </div>
  );
}
