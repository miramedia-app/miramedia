// @vitest-environment jsdom
import * as React from "react";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type {
  EncodePreviewHeader,
  EncodePreviewItemsPage,
  PreflightItem,
} from "@/lib/api/gen/models";
import {
  ENCODE_PREVIEW_EXPIRED_ID,
  ENCODE_PREVIEW_ITEMS_HEADING_ID,
  ENCODE_PREVIEW_PANEL_TITLE_ID,
  EncodePreviewDecisionList,
  type EncodePreviewDecisionListProps,
} from "./encode-preview-decision-details";

const REPORT_A = "00000000-0000-0000-0000-0000000000a1";
const REPORT_B = "00000000-0000-0000-0000-0000000000b2";
const FILE_A = "00000000-0000-0000-0000-0000000000a1";
const FILE_B = "00000000-0000-0000-0000-0000000000b2";
const FILE_SHARED = "00000000-0000-0000-0000-0000000000c3";

const MATCHES = "Matches the frozen policy. No encode effect is recorded.";
const WOULD_ENCODE = "The frozen policy would encode this file. This row is not an encode job.";

afterEach(() => {
  cleanup();
});

function item(overrides: Partial<PreflightItem> & Pick<PreflightItem, "file_id">): PreflightItem {
  return {
    kind: "movie",
    disposition: "matches",
    mismatch_reason: null,
    source_size_bytes: 10,
    hardlink_count: 1,
    embedded_subtitles: 0,
    probed: {
      video_codec: "h264",
      audio_codec: "aac",
      container: "mkv",
      height: 1080,
      hdr: false,
      source: "mediainfo",
    },
    track_changes: null,
    caveats: [],
    error_class: null,
    ...overrides,
  };
}

function header(
  overrides: Partial<EncodePreviewHeader> & Pick<EncodePreviewHeader, "preview_id">,
): EncodePreviewHeader {
  return {
    owner_user_id: "00000000-0000-0000-0000-000000000001",
    kind: null,
    limit_files: 2000,
    time_budget_seconds: 1800,
    created_at: "2026-10-17T00:00:00Z",
    queued_at: "2026-10-17T00:00:00Z",
    started_at: "2026-10-17T01:00:00Z",
    finished_at: null,
    retain_until: null,
    expired_at: null,
    policy: {
      target_video_codec: "hevc",
      target_audio_codec: "aac",
      target_container: "mkv",
      max_height: 1080,
      reencode_hdr: false,
      max_concurrent: 1,
      window_start: "00:00",
      window_end: "06:00",
      scan_interval_hours: 24,
      replace_only_if_smaller: true,
      crf: 18,
      preset: "slow",
    },
    wrapper_status: null,
    engine_status: null,
    cancel_state: "none",
    terminal: false,
    processed_count: 2,
    counts: {
      matches: 1,
      skipped_hdr: 0,
      would_encode: 1,
      probe_failed: 0,
      source_missing: 0,
    },
    counts_complete: true,
    truncated: false,
    truncation_reason: null,
    caveats: [],
    failure_reason: null,
    failure_class: null,
    schema_version: 1,
    ...overrides,
  };
}

function page(
  items: PreflightItem[],
  overrides: Partial<EncodePreviewItemsPage> = {},
): EncodePreviewItemsPage {
  return {
    preview_id: REPORT_A,
    items,
    total: items.length,
    offset: 0,
    limit: 50,
    ...overrides,
  };
}

function trigger(action: "Show" | "Hide", kind: string, fileId: string): HTMLElement {
  return screen.getByRole("button", {
    name: `${action} decision details for ${kind} ${fileId}`,
  });
}

function Harness({
  guard,
  heading = true,
  expired = false,
  title = true,
  ...props
}: EncodePreviewDecisionListProps & {
  guard?: string;
  heading?: boolean;
  expired?: boolean;
  title?: boolean;
}) {
  React.useLayoutEffect(() => {
    if (!guard) return;
    const text = document.body.textContent ?? "";
    if (text.includes(guard)) {
      throw new Error(`stale detail painted: ${guard}`);
    }
  });
  return (
    <div>
      {title ? (
        <h2 id={ENCODE_PREVIEW_PANEL_TITLE_ID} tabIndex={-1}>
          Encode preview
        </h2>
      ) : null}
      {expired ? (
        <p id={ENCODE_PREVIEW_EXPIRED_ID} tabIndex={-1}>
          No item rows remain after expiry.
        </p>
      ) : null}
      {heading ? (
        <h3 id={ENCODE_PREVIEW_ITEMS_HEADING_ID} tabIndex={-1}>
          Evaluated files
        </h3>
      ) : null}
      <EncodePreviewDecisionList {...props} />
    </div>
  );
}

function listProps(
  items: PreflightItem[],
  overrides: Partial<EncodePreviewDecisionListProps> = {},
): EncodePreviewDecisionListProps {
  const previewId = overrides.previewId === undefined ? REPORT_A : overrides.previewId;
  return {
    previewId,
    offset: 0,
    page: page(items, { preview_id: previewId ?? REPORT_A }),
    header: header({ preview_id: previewId ?? REPORT_A }),
    itemsError: false,
    storageUnavailable: false,
    ...overrides,
  };
}

describe("EncodePreviewDecisionList", () => {
  it("opens only the latest row and keeps a different kind distinct", () => {
    const movie = item({ file_id: FILE_SHARED, kind: "movie", disposition: "matches" });
    const episode = item({
      file_id: FILE_SHARED,
      kind: "episode",
      disposition: "would_encode",
      track_changes: {
        video_codec: "hevc",
        downscale: false,
        audio: "copy_all_mapped_audio",
        container: "mkv",
        embedded_subtitles_preserved: false,
      },
    });
    const other = item({ file_id: FILE_B, disposition: "would_encode" });
    render(<Harness {...listProps([movie, episode, other])} />);

    fireEvent.click(trigger("Show", "movie", FILE_SHARED));
    expect(document.body.textContent).toContain(MATCHES);
    expect(document.body.textContent).not.toContain(WOULD_ENCODE);

    fireEvent.click(trigger("Show", "episode", FILE_SHARED));
    expect(trigger("Show", "movie", FILE_SHARED).getAttribute("aria-expanded")).toBe("false");
    expect(trigger("Hide", "episode", FILE_SHARED).getAttribute("aria-expanded")).toBe("true");
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.body.textContent).toContain(WOULD_ENCODE);

    fireEvent.click(trigger("Show", "movie", FILE_B));
    expect(trigger("Show", "episode", FILE_SHARED).getAttribute("aria-expanded")).toBe("false");
    expect(trigger("Hide", "movie", FILE_B).getAttribute("aria-expanded")).toBe("true");
  });

  it("keeps the open pair after the current page is reordered", () => {
    const first = item({ file_id: FILE_A, disposition: "matches" });
    const second = item({
      file_id: FILE_B,
      disposition: "would_encode",
      source_size_bytes: 20,
    });
    const view = render(<Harness {...listProps([first, second])} />);
    fireEvent.click(trigger("Show", "movie", FILE_B));

    view.rerender(<Harness {...listProps([second, first])} />);

    expect(trigger("Hide", "movie", FILE_B).getAttribute("aria-expanded")).toBe("true");
    expect(trigger("Show", "movie", FILE_A).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).toContain(WOULD_ENCODE);
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("clears a preview change before facts render and does not reopen on return", () => {
    const sameFile = item({ file_id: FILE_SHARED, disposition: "matches", source_size_bytes: 10 });
    const view = render(<Harness {...listProps([sameFile])} />);
    fireEvent.click(trigger("Show", "movie", FILE_SHARED));

    const nextFile = item({
      file_id: FILE_SHARED,
      disposition: "would_encode",
      source_size_bytes: 80,
      track_changes: {
        video_codec: "hevc",
        downscale: false,
        audio: "copy_all_mapped_audio",
        container: "mkv",
        embedded_subtitles_preserved: false,
      },
    });
    view.rerender(
      <Harness
        {...listProps([nextFile], {
          previewId: REPORT_B,
          page: page([nextFile], { preview_id: REPORT_B }),
          header: header({ preview_id: REPORT_B }),
        })}
        guard={MATCHES}
      />,
    );

    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.body.textContent).not.toContain(WOULD_ENCODE);
    expect(trigger("Show", "movie", FILE_SHARED).getAttribute("aria-expanded")).toBe("false");

    view.rerender(<Harness {...listProps([sameFile])} />);
    expect(trigger("Show", "movie", FILE_SHARED).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("clears an offset change, including a loading page, and does not reopen on return", () => {
    const first = item({ file_id: FILE_A, disposition: "matches" });
    const view = render(<Harness {...listProps([first])} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(<Harness {...listProps([first], { offset: 50, page: null })} guard={MATCHES} />);
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(
      screen.queryByRole("button", { name: `Show decision details for movie ${FILE_A}` }),
    ).toBeNull();

    const next = item({ file_id: FILE_B, disposition: "would_encode" });
    view.rerender(
      <Harness
        {...listProps([next], {
          offset: 50,
          page: page([next], { offset: 50, total: 51 }),
        })}
      />,
    );
    expect(trigger("Show", "movie", FILE_B).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(WOULD_ENCODE);

    view.rerender(<Harness {...listProps([first])} />);
    expect(trigger("Show", "movie", FILE_A).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("replaces open facts when the same pair returns a new disposition", () => {
    const original = item({
      file_id: FILE_A,
      disposition: "matches",
      source_size_bytes: 10,
    });
    const view = render(<Harness {...listProps([original])} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));
    expect(document.body.textContent).toContain(MATCHES);
    expect(document.body.textContent).toContain("10 bytes");

    const refreshed = item({
      file_id: FILE_A,
      disposition: "would_encode",
      source_size_bytes: 0,
      mismatch_reason: "codec",
      track_changes: {
        video_codec: "hevc",
        downscale: false,
        audio: "reencode_all_mapped_audio_to_aac_stereo",
        container: "mp4",
        embedded_subtitles_preserved: false,
      },
    });
    view.rerender(<Harness {...listProps([refreshed])} />);

    expect(trigger("Hide", "movie", FILE_A).getAttribute("aria-expanded")).toBe("true");
    expect(document.body.textContent).toContain(WOULD_ENCODE);
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.body.textContent).toContain("0 bytes");
    expect(document.body.textContent).not.toContain("10 bytes");
  });

  it("closes a removed pair and focuses the items heading", () => {
    const selected = item({ file_id: FILE_A });
    const other = item({ file_id: FILE_B, disposition: "would_encode" });
    const view = render(<Harness {...listProps([selected, other])} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(<Harness {...listProps([other])} />);

    expect(
      screen.queryByRole("button", { name: `Show decision details for movie ${FILE_A}` }),
    ).toBeNull();
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.activeElement).toBe(document.getElementById(ENCODE_PREVIEW_ITEMS_HEADING_ID));
  });

  it("focuses the expiry target when the heading is gone", () => {
    const selected = item({ file_id: FILE_A });
    const view = render(<Harness {...listProps([selected])} heading={false} expired />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(
      <Harness
        {...listProps([selected], {
          header: header({ preview_id: REPORT_A, wrapper_status: "expired" }),
        })}
        heading={false}
        expired
      />,
    );

    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.activeElement).toBe(document.getElementById(ENCODE_PREVIEW_EXPIRED_ID));
  });

  it("focuses the panel title when the heading and expiry target are gone", () => {
    const selected = item({ file_id: FILE_A });
    const view = render(<Harness {...listProps([selected])} heading={false} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(<Harness {...listProps([])} heading={false} />);

    expect(document.activeElement).toBe(document.getElementById(ENCODE_PREVIEW_PANEL_TITLE_ID));
  });

  it("drops cached facts on expiry and does not reopen after recovery", () => {
    const selected = item({ file_id: FILE_A, source_size_bytes: 44 });
    const cached = page([selected]);
    const view = render(
      <Harness {...listProps([selected], { page: cached })} heading={false} expired />,
    );
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(
      <Harness
        {...listProps([selected], {
          page: cached,
          header: header({ preview_id: REPORT_A, wrapper_status: "expired" }),
        })}
        heading={false}
        expired
        guard={MATCHES}
      />,
    );
    expect(document.body.textContent).not.toContain("44 bytes");
    expect(document.activeElement).toBe(document.getElementById(ENCODE_PREVIEW_EXPIRED_ID));

    view.rerender(<Harness {...listProps([selected], { page: cached })} heading={false} expired />);
    expect(
      screen.queryByRole("button", { name: `Hide decision details for movie ${FILE_A}` }),
    ).toBeNull();
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("clears an items error and does not reopen after a successful retry", () => {
    const selected = item({ file_id: FILE_A });
    const cached = page([selected]);
    const view = render(<Harness {...listProps([selected], { page: cached })} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(
      <Harness {...listProps([selected], { page: cached, itemsError: true })} guard={MATCHES} />,
    );
    expect(document.body.textContent).not.toContain(MATCHES);

    view.rerender(<Harness {...listProps([selected], { page: cached })} />);
    expect(trigger("Show", "movie", FILE_A).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("clears an unavailable store and does not reopen after recovery", () => {
    const selected = item({ file_id: FILE_A });
    const cached = page([selected]);
    const view = render(<Harness {...listProps([selected], { page: cached })} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(
      <Harness
        {...listProps([selected], { page: cached, storageUnavailable: true, header: null })}
        guard={MATCHES}
      />,
    );
    expect(document.body.textContent).not.toContain(MATCHES);

    view.rerender(<Harness {...listProps([selected], { page: cached })} />);
    expect(trigger("Show", "movie", FILE_A).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(MATCHES);
  });

  it("returns focus to the trigger after toggle-close and Escape", () => {
    const selected = item({ file_id: FILE_A });
    render(<Harness {...listProps([selected])} />);
    const button = trigger("Show", "movie", FILE_A);
    fireEvent.click(button);

    fireEvent.click(trigger("Hide", "movie", FILE_A));
    const closed = trigger("Show", "movie", FILE_A);
    expect(closed.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(closed);
    expect(document.body.textContent).not.toContain(MATCHES);

    fireEvent.click(closed);
    fireEvent.keyDown(trigger("Hide", "movie", FILE_A), { key: "Escape" });
    const afterEscape = trigger("Show", "movie", FILE_A);
    expect(afterEscape.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(afterEscape);
  });

  it("keeps the pair selected when a terminal refresh replaces its facts", () => {
    const original = item({ file_id: FILE_A, disposition: "matches", source_size_bytes: 10 });
    const view = render(
      <Harness
        {...listProps([original], {
          header: header({ preview_id: REPORT_A, terminal: false, engine_status: null }),
        })}
      />,
    );
    fireEvent.click(trigger("Show", "movie", FILE_A));

    const refreshed = item({
      file_id: FILE_A,
      disposition: "probe_failed",
      source_size_bytes: 10,
      probed: null,
      error_class: "OSError",
    });
    view.rerender(
      <Harness
        {...listProps([refreshed], {
          header: header({
            preview_id: REPORT_A,
            terminal: true,
            engine_status: "completed",
            wrapper_status: null,
            finished_at: "2026-10-17T02:00:00Z",
          }),
        })}
      />,
    );

    expect(trigger("Hide", "movie", FILE_A).getAttribute("aria-expanded")).toBe("true");
    expect(document.body.textContent).toContain(
      "ffprobe could not read this file. MiraMedia does not encode it.",
    );
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.body.textContent).toContain("OSError");
  });

  it("shows unrecorded track-change children and keeps preservation false only when recorded", () => {
    const unrecorded = item({ file_id: FILE_A, disposition: "matches", track_changes: null });
    const recorded = item({
      file_id: FILE_B,
      disposition: "would_encode",
      hardlink_count: 2,
      embedded_subtitles: 3,
      track_changes: {
        video_codec: "hevc",
        downscale: false,
        audio: "copy_all_mapped_audio",
        container: "mkv",
        embedded_subtitles_preserved: false,
      },
    });
    render(<Harness {...listProps([unrecorded, recorded])} />);

    fireEvent.click(trigger("Show", "movie", FILE_A));
    const closedText = document.body.textContent ?? "";
    for (const fact of [
      "Expected video codec: not recorded",
      "Expected container: not recorded",
      "Downscale: not recorded",
      "Audio effect: not recorded",
      "Embedded subtitles preserved: not recorded",
    ]) {
      expect(closedText).toContain(fact);
    }
    expect(closedText).not.toContain("Embedded subtitles preserved: false");
    expect(closedText).not.toContain("An encode would not keep embedded subtitle streams.");

    fireEvent.click(trigger("Show", "movie", FILE_B));
    const openText = document.body.textContent ?? "";
    expect(openText).toContain("Expected video codec: hevc");
    expect(openText).toContain("Embedded subtitles preserved: false.");
    expect(openText).toContain("This file would lose 3.");
    expect(openText).toContain("A replacement does not free this space");
    expect(openText).not.toContain("Embedded subtitles preserved: not recorded");
  });

  it("does not show details from a missing or misaligned page", () => {
    const selected = item({ file_id: FILE_A, disposition: "matches", source_size_bytes: 15 });
    const aligned = page([selected]);
    const view = render(<Harness {...listProps([selected], { page: aligned })} />);
    fireEvent.click(trigger("Show", "movie", FILE_A));

    view.rerender(
      <Harness
        {...listProps([selected], {
          page: page([selected], { preview_id: REPORT_B }),
        })}
        guard={MATCHES}
      />,
    );
    expect(document.body.textContent).not.toContain(MATCHES);
    expect(document.body.textContent).not.toContain("15 bytes");

    view.rerender(
      <Harness {...listProps([selected], { page: page([selected], { offset: 50 }) })} />,
    );
    expect(document.body.textContent).not.toContain(MATCHES);

    view.rerender(
      <Harness {...listProps([selected], { page: page([selected], { limit: 100 }) })} />,
    );
    expect(document.body.textContent).not.toContain(MATCHES);

    view.rerender(<Harness {...listProps([selected], { page: null })} />);
    expect(document.body.textContent).not.toContain(MATCHES);

    view.rerender(<Harness {...listProps([selected], { page: aligned })} />);
    expect(trigger("Show", "movie", FILE_A).getAttribute("aria-expanded")).toBe("false");
    expect(document.body.textContent).not.toContain(MATCHES);
  });
});
