// The document around every page: theme tokens, styles, and the lab script.
import fs from 'node:fs';
import path from 'node:path';
import { ROOT } from '../lab/root.mjs';

/** The theme tokens come straight from the app, so a token change in the product shows here at once. */
const tokens = () => {
  const css = fs.readFileSync(path.join(ROOT, '../web/src/app/globals.css'), 'utf8');
  const block = (selector) => css.match(new RegExp(`^${selector} \\{([\\s\\S]*?)^\\}`, 'm'))[1].trim();
  return `:root{${block(':root')}color-scheme:light}:root[data-mode="dark"]{${block('\\.dark')}color-scheme:dark}`.replace(/\s+/g, ' ');
};
/** Touch styles apply on narrow screens and on touch devices, the same rule as useIsMobile() in the app. */
const TOUCH = '(max-width: 1023.98px), (pointer: coarse)';
/** app.css first. The others hold the styles of one group of pages. */
const SHEETS = ['app', 'library', 'activity', 'settings', 'planned', 'pages', 'surfaces'];
const css = (href) => `<link rel="stylesheet" href="${href}">`;

export const doc = (look, page, { title, area, body, mode }) => `<!doctype html>
<html lang="en" data-look="${look.id}" data-area="${area}" data-page="${page}" data-mode="${mode || look.mode}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex">
<title>${title} · ${look.name}</title>
<link rel="icon" href="/product/logo.svg">
<style>${tokens()}</style>
${SHEETS.map((name) => css(`/looks/css/${name}.css`)).join('\n')}
<link rel="stylesheet" href="/looks/css/touch.css" media="${TOUCH}">
${css(`/looks/skins/${look.id}.css`)}
<script src="/lab/ui/page.js" data-lab-page defer></script>
</head>
<body>
${body}
</body>
</html>`;
