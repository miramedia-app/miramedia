// The lab shows this collection as "Looks": the product as it is now and its future directions. Data: designs.mjs. Templates: pages/. Styles: css/ and skins/.
import fs from 'node:fs';
import path from 'node:path';
import { ROOT } from '../lab/root.mjs';
import { GROUPS, LOOKS } from './designs.mjs';
import { render } from './render.mjs';

const PHONE = ['390', 190];
const ALL = [['1440', 470], ['1180', 400], ['820', 250], PHONE];
const WIDE = [['1440', 470], ['820', 250], PHONE];
const BOARD = { app: ALL, mail: [['820', 330], PHONE], social: [['1440', 340]], states: [['1440', 470], PHONE], brand: [['1440', 470], PHONE] };

/** The notes of a look live at the top of its skin: "@app: text" lines. */
const LABELS = { app: 'App', touch: 'Phone and tablet', mail: 'Emails', social: 'Social', brand: 'Brand', trade: 'Trade-off' };
const notesOf = (id) => Object.fromEntries([...fs.readFileSync(path.join(ROOT, 'looks/skins', `${id}.css`), 'utf8').matchAll(/^\s*@(\w+):\s*(.+?)\s*$/gm)].map((m) => [m[1], m[2]]));

export default {
  key: 'looks',
  order: 1,
  title: 'Looks',
  sections: [{ key: 'current', title: 'Current' }, { key: 'future', title: 'Future directions' }],
  groups: GROUPS.map((g) => ({ ...g, board: BOARD[g.key] ?? WIDE, pages: g.pages.map((p) => (p.frame === 'phone' ? { ...p, board: [PHONE] } : p)) })),
  thumbs: { main: ['dashboard', 1440, 900, 640], phone: ['movie', 390, 844, 300], app: ['torrents', 1440, 900, 480], social: ['og', 1200, 630, 480] },
  items: () => LOOKS.map((look, i) => {
    const { idea, ...notes } = notesOf(look.id);
    return { ...look, name: `${i + 1}. ${look.name}`, summary: idea, facts: Object.entries(LABELS).filter(([k]) => notes[k]).map(([k, label]) => [label, notes[k]]), docs: [['How a look works', '/looks/SKINS.md']] };
  }),
  urlOf: (id, page) => `/lab/d/${id}/${page}.html`,
  render: (id, page, opt) => render(LOOKS.find((l) => l.id === id), page, opt),
};
