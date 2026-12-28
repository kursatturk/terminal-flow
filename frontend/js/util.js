export const $ = (selector, root = document) => root.querySelector(selector);

/** Build an element. Strings become text nodes, so names from files are never parsed as HTML. */
export function el(tag, attributes = {}, ...children) {
  return fill(document.createElement(tag), attributes, children);
}

export function svg(tag, attributes = {}, ...children) {
  return fill(document.createElementNS('http://www.w3.org/2000/svg', tag), attributes, children);
}

function fill(node, attributes, children) {
  for (const [key, value] of Object.entries(attributes || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.setAttribute('class', value);
    else if (key in node && typeof value !== 'string' && !(node instanceof SVGElement)) node[key] = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(3).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export const icon = (name) => svg('svg', { 'aria-hidden': 'true' }, svg('use', { href: `#i-${name}` }));
export const zoneColor = (zone) => `var(--z${zone.color})`;
export const swatch = (zone) => el('i', { class: 'swatch', style: `background:${zoneColor(zone)}` });
export const zoneName = (zone) => el('span', { class: 'zone-name' }, swatch(zone), zone.name);

export function clock(seconds, digits = 1) {
  const factor = 10 ** digits;
  const total = Math.round(seconds * factor) / factor;
  return `${Math.floor(total / 60)}:${(total % 60).toFixed(digits).padStart(digits ? digits + 3 : 2, '0')}`;
}
export const secs = (value) => (value === null || value === undefined ? '–' : `${value.toFixed(1)} s`);
export const percent = (value) => `${(value * 100).toFixed(value > 0 && value < 0.1 ? 1 : 0)}\u202f%`;
export const plural = (n, one, many = `${one}s`) => `${n.toLocaleString('en')} ${n === 1 ? one : many}`;

export async function api(path, options = {}) {
  if (options.json !== undefined) {
    options = { ...options, method: options.method || 'POST', body: JSON.stringify(options.json),
      headers: { 'Content-Type': 'application/json' } };
  }
  let reply;
  try {
    reply = await fetch(`/api/${path}`, options);
  } catch {
    throw new Error('The TerminalFlow server does not respond. Check that its window is still open.');
  }
  if (!reply.ok) {
    let detail = `The request failed (${reply.status}).`;
    try {
      const body = await reply.json();
      detail = typeof body.detail === 'string' ? body.detail
        : body.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join('. ');
    } catch { /* no JSON body */ }
    throw new Error(detail);
  }
  return options.raw ? reply : reply.status === 204 ? null : reply.json();
}

export async function download(path, options = {}) {
  const reply = await api(path, { ...options, raw: true });
  const name = /filename\*=UTF-8''([^;]+)/.exec(reply.headers.get('Content-Disposition') || '');
  const url = URL.createObjectURL(await reply.blob());
  el('a', { href: url, download: name ? decodeURIComponent(name[1]) : 'terminalflow' }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const tip = $('#tip');
export function showTip(event, text) {
  tip.textContent = text;
  tip.hidden = false;
  const box = tip.getBoundingClientRect();
  const x = event.clientX + 14 + box.width > innerWidth ? event.clientX - box.width - 14 : event.clientX + 14;
  tip.style.left = `${Math.max(4, x)}px`;
  tip.style.top = `${Math.max(4, Math.min(innerHeight - box.height - 4, event.clientY - box.height - 10))}px`;
}
export const hideTip = () => { tip.hidden = true; };

/** Hover text for any mark, shown on keyboard focus as well. */
export function tipped(node, text) {
  node.addEventListener('pointermove', (e) => showTip(e, text));
  node.addEventListener('pointerleave', hideTip);
  return node;
}

/** Value of a [[time, count], ...] step series at a time. */
export function stepAt(series, time) {
  let low = 0;
  let high = series.length - 1;
  if (high < 0 || time < series[0][0]) return 0;
  while (low < high) {
    const middle = (low + high + 1) >> 1;
    if (series[middle][0] <= time + 1e-6) low = middle; else high = middle - 1;
  }
  return series[low][1];
}
