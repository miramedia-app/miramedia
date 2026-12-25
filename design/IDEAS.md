# Open findings and ideas

The owner decides about each row. When a row is done, change its status here.

## Findings in the product

Found on 2026-12-24 while the current look was drawn from the real app. The mockup of the current look reads its colours from `web/src/app/globals.css`, so it shows the same values as the app.

| # | Finding | Where | Suggestion | Status |
|---|---|---|---|---|
| 1 | Text on the destructive button and badge has a contrast of 4.0:1 in the light theme. WCAG AA needs 4.5:1 | `web/src/components/ui/button.tsx`, `badge.tsx` | A darker red for text, the token `--danger-ink` in `looks/css/app.css` | Fixed on 2026-12-24. The light token `--destructive` is darker (5.7:1) |
| 2 | Inline code in muted text has 4.3:1 in the light theme | Settings hints and dialogs | Use the normal text colour for `code` | Fixed on 2026-12-24. The light token `--muted-foreground` is darker |
| 3 | Muted text in a selected table row has 4.1:1 in the light theme | Torrents, Imports, Encodes | A darker second line in a selected row | Fixed on 2026-12-24 with the same token as row 2 |
| 4 | The password reset email says "reset you password" | `miramedia/auth/users.py` | "reset your password" | Fixed on 2026-12-24 |
| 5 | A poster badge can show more downloaded than known episodes, for example "15/0" | Shows, from the demo data | Hide the badge or show only the first number when the total is unknown. The mockup shows the same text | Fixed on 2026-12-24. The app was correct. The demo data had a wrong number of wanted episodes |
| 6 | "Admin access required." is one line of plain text on an empty page | Pages that a normal user cannot open | Use the same empty state as the other pages | Fixed on 2026-12-24 with `web/src/components/admin-access-required.tsx` |
| 7 | Green match scores have 3.1:1 to 3.2:1 in the light theme | `web/src/components/match-confidence-pill.tsx` | A darker green in the light theme | Fixed on 2026-12-24. The high, middle and low scores each have a darker colour in the light theme and a lighter one in the dark theme |
| 8 | The destructive button has 3.8:1 to 4.4:1 in the dark theme while the pointer is on it. This is a calculated value | `web/src/components/ui/button.tsx` | A lighter red for the text, or a weaker hover fill | Fixed on 2026-12-24. The fill is weaker in the dark theme: 10%, and 15% on hover. Before, the text also failed at rest in a dialog footer (4.3:1) |
| 9 | A normal user who types the address of Settings, Indexers or Logs sees the page frame with failed requests, not "Admin access required" | `web/src/app/(dashboard)/dashboard/system/` | Use `AdminAccessRequired` there too | Fixed on 2026-12-24 with one check in `system/layout.tsx` |
| 10 | Yellow, amber and red-500 text outside the match scores is too light in the light theme, for example the star rating (2.9:1) and error messages (3.8:1). Calculated values | `add-media-card.tsx`, `movies/page.tsx`, `shows/page.tsx`, `scores-tab.tsx`, `torrents-tab.tsx`, `logs/page.tsx`, `import-list-config.tsx`, `add-torrent-dialog.tsx`, `download-media-dialog.tsx` | The same colour pairs as row 7 | Fixed on 2026-12-24. Warnings and ratings use the pair of row 7, and errors use `text-destructive`. The small status icons have the same colours |

## Design choices that need a decision

The documents for planned features leave these points open. The mockups show one answer for each.

| # | Page | Answer in the mockup |
|---|---|---|
| 1 | Collections | Cards with up to three posters and the rules as badges |
| 2 | Saved views | Stored on the server and opened from a "Views" menu, first on Torrents |
| 3 | Calendar link | A dialog on Upcoming with Copy, Rotate and Revoke. The full link shows one time |
| 4 | Release feeds, Viewing sync, Recovery | New tabs in Status |
| 5 | Storage repair | One action only: dismiss a mismatch after a new check |
| 6 | My notifications | A card with the external destinations. No document asks for it |
| 7 | Sessions | Two-factor sign-in without recovery codes |
| 8 | Emails | Invite, request approved, weekly summary and test message do not exist in the product. The product emails have no HTML design now |
| 9 | Website home | A public home page for the project. The product has only the documentation |

## Ideas for the looks

| # | Idea | Why |
|---|---|---|
| 1 | Choose one direction, or choose one look for each area | The looks share their markup, so parts of two looks can go together |
| 2 | Marquee: a blurred poster behind the title page | The title page has a plain band now. It needs one more element in `hero()` |
| 3 | Booth: hide a table column that is empty in every row | The episode table shows three empty columns |
| 4 | Matinee: a compact mode for the System pages | Fewer rows fit on the screen than in the current look |
