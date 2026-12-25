# Looks

A look is one CSS file, `skins/<id>.css`, that restyles every page. The markup is the same for all looks. `1-current` has no rules, because `css/app.css` is the product as it is now.

Load order: the tokens of `web/src/app/globals.css` (read by `lib.mjs`), `css/app.css`, the files for one group of pages (`library`, `activity`, `settings`, `planned`, `pages`, `surfaces`), `css/touch.css` (touch only), `skins/<id>.css`.

## File format

```css
/*
@idea: One sentence: what this look is.
@app: What changes in the app.
@touch: What changes on a phone and a tablet.
@mail: The emails.
@social: The social images.
@brand: Mark, colour and type.
@trade: What this look costs or makes worse.
*/
:root { ... }                      /* light theme and knobs */
:root[data-mode="dark"] { ... }    /* dark theme */
@media (min-width: 1024px) and (pointer: fine) { ... }      /* desktop only: the frame */
@media (max-width: 1023.98px), (pointer: coarse) { ... }    /* touch only. Copy this line exactly: the lab turns it on for a tablet on its side */
```

The notes show in the lab beside the pages. Keep each note under 160 characters, concrete, with no sales words.

## What you can change

- **Tokens:** `--background --foreground --card --popover --primary --primary-foreground --secondary --muted --muted-foreground --accent --border --input --ring --destructive --sidebar --sidebar-accent`, and `--ok --warn --danger-ink`. Set them for both themes.
- **Knobs** (top of `css/app.css`): `--font --mono --title --title-w --track --side-w --h --r-card --r-ctl --r-poster --r-badge --gap --row`.
- **Any class** in `css/`. `html` has `data-area` (app, signin, mail, social, website, brand), `data-page` and `data-mode`.
- **The frame:** `.shell` holds `.side` (`.side-h`, `.side-n`, `.side-f`), `.inset` (`.top`, `.page`) and `.tabbar`. A look can turn the side menu into a top bar or an icon rail with CSS only.

## Rules

- Change at least the layout of the frame, the type, and the way a title or a list looks. A new accent colour alone is not a look.
- Lists and settings stay calm and dense enough to work with. Put the strong idea in the dashboard, a title page, sign-in, social images and emails.
- Text contrast 4.5:1, large text 3:1, in both themes. Touch targets 44 px. No sideways scroll at 360 px.
- The mark (`mark()` in `parts.mjs`) keeps its shape. Its colour can change.
- No gradient text, no thick border on one side of a card, no emoji, no outside requests. Fonts come from `/shared/fonts/`; add the licence to `shared/fonts/LICENSES.md`.
- Pictures: only the public-domain library in `/media/` (see `web/content/docs/screenshot-sources.mdx`) and `/product/`.
- Do not edit `css/`, `parts.mjs` or `pages/` for one look. Fix a shared defect for all looks.
