// Runs inside every page the lab shows: keeps links in the lab and tells the tool which page is open.
const root = document.documentElement;
document.addEventListener('click', (e) => {
  const href = e.target.closest('a[href]')?.getAttribute('href');
  // Outside links, product addresses (/go/whatsapp) and empty anchors do nothing in a design.
  if (href && (/^(https?:|mailto:|tel:|\/)/.test(href) || (href.startsWith('#') && !(href.length > 1 && document.getElementById(href.slice(1)))))) e.preventDefault();
});
document.addEventListener('submit', (e) => { if (!e.target.action.startsWith(location.origin)) e.preventDefault(); });
const mode = new URLSearchParams(location.search).get('mode');
if (mode === 'dark' || mode === 'light') root.dataset.mode = mode;
// Touch styles normally follow the screen. ?touch=1 turns them on for a tablet on its side, which is as wide as a laptop.
const turnOn = (rules) => {
  for (const { media } of rules) {
    if (media?.mediaText.includes('max-width: 1023.98px')) media.mediaText = 'all';
    else if (media?.mediaText.includes('pointer')) media.mediaText = 'not all'; // Desktop only.
  }
};
if (new URLSearchParams(location.search).has('touch')) {
  document.querySelectorAll('link[media*="coarse"]').forEach((l) => { l.media = 'all'; });
  for (const sheet of document.styleSheets) turnOn(sheet.cssRules);
}
const hex = (c) => { const x = document.createElement('canvas').getContext('2d'); x.fillStyle = c; x.fillRect(0, 0, 1, 1); return `#${[...x.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v.toString(16).padStart(2, '0')).join('')}`.toUpperCase(); };
for (const s of document.querySelectorAll('[data-hex]')) s.parentElement.querySelector('small').textContent = hex(getComputedStyle(s).backgroundColor);
if (parent !== window) {
  parent.postMessage({ lab: 'page', path: location.pathname }, location.origin);
  addEventListener('keydown', (e) => { if (/^Arrow(Left|Right|Up|Down)$/.test(e.key) && !e.defaultPrevented && !e.target.closest('input, textarea, select, [role="tab"]')) parent.postMessage({ lab: 'key', key: e.key }, location.origin); });
}
