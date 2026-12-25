# Designs

Every design of MiraMedia: how the product looks now, and where it can go. These are mockups in code, not product code. Start the design lab to look at them:

```
make design-lab        # http://127.0.0.1:8098/lab/   (or: node design/lab/serve.mjs)
```

The lab needs Node only. `check`, `shot` and `thumbs` also need `make frontend-bootstrap` and Playwright Chromium.

| Folder | What is in it |
|---|---|
| `looks/` | Four looks for the whole product. Each look draws the same 120 pages: app, dialogs, settings, sign-in, states, planned features, emails, social images, website, docs and brand |
| `features/` | Written designs for features. Most of them are private notes that Git ignores. See `features/README.md` |
| `shared/` | Icons and fonts that the looks use, with the font licences |
| `archive/` | Saved versions of looks, made by `lab/version.mjs` |
| `lab/` | The tool only |

| Look | Status | Idea |
|---|---|---|
| `1-current` | Built | The product as it is. It reads its colours from `web/src/app/globals.css` each time, so a change in the product shows here |
| `2-marquee` | Open | A cinema front: a top bar, large posters and heavy condensed titles |
| `3-booth` | Open | The operator's room: an icon rail, thin lines and dense tables |
| `4-matinee` | Open | For the whole household: light, large, and a menu at the bottom |

Open findings and ideas are in `IDEAS.md`.

## Use the lab

- The address holds the state, so you can copy a link to a page, a width, a theme or a comparison.
- Widths: 1920, 1440, 1280, 1180 (a tablet on its side, with the touch layout), 820, 844, 390 and 360.
- Compare puts looks or versions side by side.
- Restart the lab after you change a `.mjs` file. A change in a CSS file shows after a reload.

## Check a change

```
node design/lab/check.mjs                              # all looks and saved versions, or: make design-check
node design/lab/check.mjs 1-current torrents,imports   # some pages of one look
node design/lab/shot.mjs 1-current,4-matinee movie,movie@light 1440,390 /tmp/shots
node design/lab/thumbs.mjs 4-matinee                   # the overview pictures, needs cwebp
```

`check` opens each page at 360, 820 and 1440 pixels in its own theme, and at 1440 in the other theme. It reports failed requests, script errors, outside requests, sideways scroll and low text contrast. It does not see an overlap or an ugly page, so also look at the pictures.

## Change a design

| Task | Where |
|---|---|
| Change a page | `looks/pages/<group>.mjs`. Build it from the parts in `looks/parts.mjs` |
| Add a page | Add a row to its group in `looks/designs.mjs` and a template with the same key in `looks/pages/` |
| Change the style of one look | `looks/skins/<look>.css`. The rules are in `looks/SKINS.md` |
| Add a look | Add a row in `looks/designs.mjs` with the next free number, and `looks/skins/<id>.css`. The markup stays the same |
| Use a new icon | Add its Lucide name in `shared/icons.build.mjs`, then run `node design/shared/icons.build.mjs` |

- When the product changes, change `1-current` in the same way. `looks/css/app.css` and the page templates copy the values and texts of `web/src/`.
- Use only the public-domain demo library in `looks/library.mjs`. The lab serves its pictures from `web/scripts/screenshots/media/`. The sources are in `web/content/docs/screenshot-sources.mdx`.
- This repository is public. Do not write a security weakness that is not fixed, or a private address, in a design.
- The pictures in `web/content/screenshots/` are captures of the real product for the documentation. `make screenshots` makes them. They are not designs.

## Save a version before you change a design

```
node design/lab/version.mjs 2-marquee "Before the new title page"
node design/lab/version.mjs future "Directions as first shown"    # every look in a section, or a collection (looks)
node design/lab/version.mjs list
```

This saves every page of the look in `archive/<collection>/<look>/v1`, then `v2`, and so on. The lab shows "Latest" and each version. Styles, fonts and pictures go to `archive/assets/`, named by their content, so versions share them and a later change cannot alter them. If nothing changed, the tool saves nothing. Never edit a file in `archive/`.

## Add a new kind of design

Make a folder with a `collection.mjs`. The lab finds it when the server starts. `looks/collection.mjs` is the example.

```js
export default {
  key: 'logos', order: 2, title: 'Logos',
  sections: [{ key: 'logos', title: 'Logos' }],
  groups: [{ key: 'logo', label: 'Logo', board: [['1440', 520]], pages: [{ key: 'sheet', label: 'Sheet', frame: 'page' }] }],
  thumbs: { main: ['sheet', 1440, 900, 640] },   // page, width, height, picture width
  items: () => [{ id: 'logo-1', name: '1. Name', section: 'logos', status: 'open', summary: 'One sentence.', pages: ['sheet'] }],
  urlOf: (id, page) => `/logos/${id}.html`,
};
```

`id` must be unique in the whole lab. `board` is a list of [screen width, size on the board]. `frame` is `'page'`, `'phone'`, or a fixed `[width, height]`. Optional fields of an item: `status` (`open`, `chosen`, `built`, `not-chosen`, `retired`), `mode` (`light` or `dark`), `facts` (`[label, text]`), `docs` (`[label, url]`) and `shot` (a CSS selector for the overview picture). A collection that draws its pages in code adds `render(id, page, { mode })` and returns `/lab/d/<id>/<page>.html` from `urlOf`.
