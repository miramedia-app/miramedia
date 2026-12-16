import { expect, test } from "@playwright/test";
import type { Locator, Page } from "@playwright/test";
import { installApiMock } from "./fixtures";
import { createSettingsMockState, settingsApiRoutes } from "./settings-fixtures";

// Open/close animations run on Base UI's `data-starting-style` /
// `data-ending-style` attributes plus plain CSS transitions. A MutationObserver
// records each attribute flip together with the popup's computed transition at
// that moment, so the specs prove the transition is wired (not just that the
// classes exist) without sleeping.

interface StyleEvent {
  slot: string | null;
  attr: "data-starting-style" | "data-ending-style";
  present: boolean;
  duration: string;
  property: string;
}

type AnimWindow = Window & { __anim: StyleEvent[] };

async function recordStyleAttributes(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as AnimWindow;
    w.__anim = [];
    const attrs = ["data-starting-style", "data-ending-style"] as const;
    const push = (el: Element, attr: (typeof attrs)[number]) => {
      const cs = getComputedStyle(el);
      w.__anim.push({
        slot: el.getAttribute("data-slot"),
        attr,
        present: el.hasAttribute(attr),
        duration: cs.transitionDuration,
        property: cs.transitionProperty,
      });
    };
    new MutationObserver((records) => {
      for (const r of records) {
        if (r.type === "attributes") {
          push(r.target as Element, r.attributeName as (typeof attrs)[number]);
          continue;
        }
        for (const node of r.addedNodes) {
          if (!(node instanceof Element)) continue;
          for (const el of [node, ...node.querySelectorAll("*")]) {
            for (const attr of attrs) if (el.hasAttribute(attr)) push(el, attr);
          }
        }
      }
    }).observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: [...attrs],
    });
  });
}

function eventsFor(page: Page, slot: string, attr: StyleEvent["attr"]) {
  return page.evaluate(
    ([s, a]) =>
      (window as unknown as AnimWindow).__anim.filter((e) => e.slot === s && e.attr === a),
    [slot, attr] as const,
  );
}

function seconds(duration: string) {
  return Math.max(...duration.split(",").map((d) => parseFloat(d) || 0));
}

/**
 * The popup transitioned in (start style set, then cleared with a live
 * transition) and, once closed, out and away. Base UI marks a popup
 * `data-instant` while it first positions it, so the transition is sampled
 * when the starting style is removed: that is when it actually runs.
 */
async function expectAnimatedCycle(
  page: Page,
  slot: string,
  open: () => Promise<void>,
  close: () => Promise<void>,
) {
  const popup = page.locator(`[data-slot="${slot}"]`);
  await recordStyleAttributes(page);

  await open();
  await expect(popup).toBeVisible();
  await expect(popup).not.toHaveAttribute("data-starting-style");
  await expect
    .poll(async () => (await eventsFor(page, slot, "data-starting-style")).map((e) => e.present))
    .toEqual(expect.arrayContaining([true, false]));
  const starts = await eventsFor(page, slot, "data-starting-style");
  const release = starts.find((e) => !e.present)!;
  expect(seconds(release.duration)).toBeGreaterThan(0);
  expect(release.property).toContain("opacity");
  await expect(popup).toHaveCSS("opacity", "1");

  await close();
  await expect.poll(() => eventsFor(page, slot, "data-ending-style")).not.toHaveLength(0);
  const ends = await eventsFor(page, slot, "data-ending-style");
  expect(ends[0]?.present).toBe(true);
  expect(seconds(ends[0]!.duration)).toBeGreaterThan(0);
  expect(ends[0]!.property).toContain("opacity");
  await expect(popup).toHaveCount(0);
}

/** Outside press: Base UI skips the exit transition for Escape on menus (`data-instant="dismiss"`). */
const clickOutside = (page: Page) => () => page.mouse.click(2, 2);

async function openAddTorrent(page: Page): Promise<Locator> {
  await installApiMock(page, {
    "GET /api/v1/torrents": () => ({ body: [], headers: { "x-total-count": "0" } }),
  });
  await page.goto("/dashboard/torrents/");
  return page.getByTestId("add-torrent-trigger");
}

test("dialog fades and zooms in and out, backdrop included", async ({ page }) => {
  const trigger = await openAddTorrent(page);
  await expectAnimatedCycle(
    page,
    "dialog-content",
    () => trigger.click(),
    () => page.keyboard.press("Escape"),
  );
  await expect(page.locator('[data-slot="dialog-overlay"]')).toHaveCount(0);
});

test("dropdown menu transitions in and out", async ({ page }) => {
  await openAddTorrent(page);
  const trigger = page.locator('[data-sidebar="footer"] button').first();
  await expectAnimatedCycle(
    page,
    "dropdown-menu-content",
    () => trigger.click(),
    clickOutside(page),
  );
});

test("popover transitions in and out", async ({ page }) => {
  await openAddTorrent(page);
  const input = page.getByRole("combobox").first();
  await expectAnimatedCycle(
    page,
    "data-list-search-filter-content",
    () => input.click(),
    clickOutside(page),
  );
});

test("select opens and closes; the trigger-aligned popup skips motion", async ({ page }) => {
  await installApiMock(page, settingsApiRoutes(createSettingsMockState()));
  await page.goto("/dashboard/system/settings/");
  await expect(page.getByRole("tab", { name: "General" })).toBeVisible();
  const trigger = page.locator('[data-slot="select-trigger"]:visible').first();
  const popup = page.locator('[data-slot="select-content"]');
  await trigger.click();
  await expect(popup).toBeVisible();
  // `alignItemWithTrigger` overlays the popup on its trigger (data-side="none"),
  // where a zoom/slide would misalign the selected item; Base UI's docs disable it.
  await expect(popup).toHaveAttribute("data-side", "none");
  await expect(popup).toHaveCSS("transition-property", "none");
  await expect(popup).toHaveCSS("opacity", "1");
  await page.getByRole("option").first().click();
  await expect(popup).toBeHidden();
});

test("tooltip transitions in and out", async ({ page }) => {
  // The manual-add review step shows a confidence pill whose breakdown is a tooltip.
  await installApiMock(page, {
    "GET /api/v1/torrents": () => ({ body: [], headers: { "x-total-count": "0" } }),
    "POST /api/v1/torrents/manual/parse": () => ({
      body: {
        download_token: "22222222-2222-2222-2222-222222222222",
        title: "Example Show S01",
        quality: 2,
        seasons: [1],
        episodes: [],
        candidates: [
          {
            media_type: "show",
            media_id: "11111111-1111-1111-1111-111111111111",
            media_name: "Example Show",
            media_year: 2020,
            confidence: 0.9,
            breakdown: {
              overlap_words: ["example", "show"],
              media_word_count: 2,
              title_word_count: 3,
              base_score: 0.8,
              year_boost: 0.1,
            },
          },
        ],
      },
    }),
    "GET /api/v1/shows/libraries": () => ({ body: [] }),
  });
  await page.goto("/dashboard/torrents/");
  await page.getByTestId("add-torrent-trigger").click();
  await page.locator("#magnet-link").fill("magnet:?xt=urn:btih:" + "0".repeat(40));
  await page.getByTestId("parse-torrent-submit").click();
  const pill = page.getByText("90%").locator("visible=true").first();
  await expect(pill).toBeVisible();
  await expectAnimatedCycle(
    page,
    "tooltip-content",
    () => pill.hover(),
    () => page.mouse.move(2, 2),
  );
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });

  test("dialog and menu do not transition", async ({ page }) => {
    const trigger = await openAddTorrent(page);
    await trigger.click();
    const dialog = page.locator('[data-slot="dialog-content"]');
    await expect(dialog).toBeVisible();
    await expect(dialog).toHaveCSS("transition-property", "none");
    await expect(page.locator('[data-slot="dialog-overlay"]')).toHaveCSS(
      "transition-property",
      "none",
    );
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);

    await page.locator('[data-sidebar="footer"] button').first().click();
    await expect(page.locator('[data-slot="dropdown-menu-content"]')).toHaveCSS(
      "transition-property",
      "none",
    );
  });
});
