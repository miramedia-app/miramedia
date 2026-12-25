// The demo library of every design: the public-domain titles of web/scripts/screenshots/library.mjs. No other film or show may appear.
import fs from 'node:fs';
const t = (key, name, year, kind, more = {}) => ({ key, name, year, kind, img: `/media/${key}.jpg`, page: kind === 'show' ? 'show' : 'movie', ...more });
export const houdini = t('houdini', 'The Master Mystery', 1918, 'show', { episodes: 15 });
export const cross = t('cross', 'Mystery of the Double Cross', 1917, 'show', { episodes: 15, missing: true });
export const raider = t('raider', 'The Lightning Raider', 1919, 'show', { episodes: 15 });
export const pauline = t('pauline', 'The Perils of Pauline', 1914, 'show', { episodes: 20, missing: true });
export const elaine = t('elaine', 'The Exploits of Elaine', 1914, 'show', { episodes: 14, genres: ['Mystery', 'Adventure'], cast: 'Pearl White, Arnold Daly, Creighton Hale', overview: "After her father's death, Elaine Dodge joins detective Craig Kennedy in the hunt for a criminal known as the Clutching Hand." });
export const general = t('general', 'The General', 1926, 'movie');
export const phantom = t('phantom', 'The Phantom of the Opera', 1925, 'movie', { missing: true });
export const circus = t('circus', 'The Circus', 1928, 'movie');
export const world = t('world', 'The Lost World', 1925, 'movie');
export const train = t('train', 'The Great Train Robbery', 1903, 'movie', { runtime: '0h 13m', genres: ['Western', 'Action'], cast: 'Justus D. Barnes, Gilbert M. Anderson', overview: "Four outlaws take over a telegraph office and hold up a train. The operator's daughter arrives just in time to help him sound the alarm." });
/** Shows and movies in the order of the dashboard. `missing` means: not in the library yet. */
export const SHOWS = [houdini, cross, raider, pauline, elaine];
export const MOVIES = [general, phantom, circus, train, world];
export const EPISODES = ['The Clutching Hand', 'The Twilight Sleep', 'The Vanishing Jewels', 'The Frozen Safe', 'The Poisoned Room', 'The Vampire', 'The Double Trap', 'The Hidden Voice', 'The Death Ray', 'The Life Current', 'The Hour of Three', 'The Blood Crystals', 'The Devil Worshippers', 'The Reckoning'];
export const USERS = ['demo', 'alex', 'sam', 'casey'].map((u) => `${u}@film.test`);
export const VERSION = JSON.parse(fs.readFileSync(new URL('../../web/package.json', import.meta.url), 'utf8')).version;
