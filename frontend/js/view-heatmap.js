import { api, clock, download, el } from './util.js';
import { S, changed, on, results } from './state.js';
import { notice } from './main.js';

const look = { mode: 'heat', opacity: 0.75, smoothing: 0.015, split: 0.5 };
let parts = null;
let request = 0;
let objectUrl = null;

export const title = () => 'Heatmap';
export const subtitle = () => `${S.analysis.title}. Where people stood, and for how long, in the picture.`;

const query = () => `start=${S.range[0].toFixed(3)}&end=${S.range[1].toFixed(3)}&smoothing=${look.smoothing}`;

export function render(container) {
  const { width, height } = S.analysis.run;
  const { start, end } = results().time;
  const layer = el('img', { class: 'heat-layer', alt: 'Heatmap of pedestrian occupancy' });
  const handle = el('div', { class: 'split-handle', role: 'slider', tabindex: 0, 'aria-label': 'Position of the divider', 'aria-valuemin': 0, 'aria-valuemax': 100 });
  const tags = [el('span', { class: 'stage-tag', style: 'left:8px' }, 'Original'), el('span', { class: 'stage-tag', style: 'right:8px' }, 'Heatmap')];
  const picture = el('div', { class: 'stage', style: `aspect-ratio:${width}/${height};max-width:calc(68vh * ${width / height})` },
    el('img', { src: `/api/analyses/${S.analysis.id}/reference`, alt: 'Reference frame without most moving people', draggable: false }), layer, handle, tags);
  const modes = [['heat', 'Heatmap'], ['original', 'Original'], ['compare', 'Compare']];
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Picture' }, modes.map(([key, text]) => el('button', { type: 'button', 'data-mode': key, onclick: () => { look.mode = key; paint(); } }, text)));
  const maximum = el('span', {}, '–');
  const total = el('strong', { class: 'big' }, '–');
  const from = el('input', { type: 'range', min: String(start), max: String(end), step: '0.1', value: String(S.range[0]), 'aria-label': 'Start of the time range' });
  const to = el('input', { type: 'range', min: String(start), max: String(end), step: '0.1', value: String(S.range[1]), 'aria-label': 'End of the time range' });
  const rangeText = el('output', {});
  const least = Math.min(1, (end - start) / 4);
  from.addEventListener('input', () => { S.range = [Math.min(Number(from.value), S.range[1] - least), S.range[1]]; from.value = String(S.range[0]); ranged(); });
  to.addEventListener('input', () => { S.range = [S.range[0], Math.max(Number(to.value), S.range[0] + least)]; to.value = String(S.range[1]); ranged(); });
  const option = (label, key, min, max, step, format, after) => {
    const output = el('output', {}, format(look[key]));
    return el('label', { class: 'field' }, el('span', {}, label, output), el('input', { type: 'range', min: String(min), max: String(max), step: String(step), value: String(look[key]), oninput: (e) => { look[key] = Number(e.target.value); output.textContent = format(look[key]); after(); } }));
  };
  parts = { from, to, layer, handle, tags, seg, maximum, total, rangeText };

  const drag = (event) => { const box = picture.getBoundingClientRect(); look.split = Math.min(0.98, Math.max(0.02, (event.clientX - box.left) / box.width)); paint(); };
  handle.addEventListener('pointerdown', (e) => { handle.setPointerCapture(e.pointerId); handle.onpointermove = drag; });
  handle.addEventListener('pointerup', () => { handle.onpointermove = null; });
  handle.addEventListener('keydown', (e) => { const step = { ArrowLeft: -0.02, ArrowRight: 0.02 }[e.key]; if (step) { look.split = Math.min(0.98, Math.max(0.02, look.split + step)); paint(); e.preventDefault(); } });

  container.replaceChildren(el('div', { class: 'cols video' },
    el('section', { class: 'panel' }, el('div', { class: 'stage-wrap' }, picture), el('div', { class: 'stage-bar' }, seg,
      el('button', { type: 'button', class: 'btn push', onclick: save }, 'Download image'))),
    el('div', { class: 'panel' },
      el('header', {}, el('h2', {}, 'Occupancy scale')),
      el('div', { class: 'body', style: 'display:grid;gap:8px' }, el('div', { class: 'scale-bar', style: `background:${gradient()}` }), el('div', { class: 'scale-ends' }, el('span', {}, '0'), maximum),
        el('p', { class: 'muted small' }, 'Person-seconds per 1\u202f% of the picture area. The scale adapts to the selected time range.')),
      el('div', { class: 'group' }, el('div', { class: 'field' }, el('span', {}, el('strong', {}, 'Time range'), rangeText), from, to),
        el('div', { style: 'display:flex;justify-content:space-between;align-items:center' }, el('span', {}, 'Total presence'), total)),
      el('div', { class: 'group' }, option('Overlay opacity', 'opacity', 0.1, 1, 0.05, (v) => `${Math.round(v * 100)}\u202f%`, paint),
        option('Smoothing', 'smoothing', 0, 0.05, 0.005, (v) => `${(v * 100).toFixed(1)}\u202f% of width`, load)),
      el('div', { class: 'group muted small' }, el('p', {}, 'Built from the ground point of every tracked detection, weighted by the time each frame stands for.'),
        el('p', {}, 'This is picture space. Areas far from the camera look smaller, so it is not a density in people per square metre.')))));
  paint();
  ranged();
}

function ranged() {
  parts.rangeText.textContent = `${clock(S.range[0])} to ${clock(S.range[1])}`;
  changed('range');
  load();
}

let timer = null;
function load() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const mine = ++request;
    try {
      const reply = await api(`analyses/${S.analysis.id}/heatmap.png?${query()}`, { raw: true });
      const blob = await reply.blob();
      if (mine !== request || !parts.layer.isConnected) return;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      objectUrl = URL.createObjectURL(blob);
      parts.layer.src = objectUrl;
      parts.maximum.textContent = reply.headers.get('X-Scale-Maximum');
      parts.total.textContent = `${Number(reply.headers.get('X-Person-Seconds')).toLocaleString('en', { maximumFractionDigits: 0 })} person-seconds`;
    } catch (error) { notice(error.message, true); }
  }, 60);
}

function paint() {
  const { layer, handle, tags, seg } = parts;
  layer.style.opacity = look.mode === 'original' ? 0 : look.opacity;
  layer.style.clipPath = look.mode === 'compare' ? `inset(0 0 0 ${look.split * 100}%)` : 'none';
  handle.hidden = look.mode !== 'compare';
  handle.style.left = `${look.split * 100}%`;
  handle.setAttribute('aria-valuenow', Math.round(look.split * 100));
  tags.forEach((tag) => { tag.hidden = look.mode !== 'compare'; });
  seg.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.mode === look.mode)));
}

export const exportPath = () => `analyses/${S.analysis.id}/exports/heatmap.png?${query()}&opacity=${look.opacity}`;
async function save() { try { await download(exportPath()); } catch (error) { notice(error.message, true); } }

// Same colours as heatmap.ramp in the server: OpenCV's inferno map from index 60 to 245.
const gradient = () => 'linear-gradient(90deg,#410967,#6a176e,#932667,#bc3754,#dd513a,#f37819,#fca50a,#f6d746,#f3f68a)';
on('analysis', () => { parts = null; });
on('range-picked', () => {
  if (!parts?.layer.isConnected) return;
  [parts.from.value, parts.to.value] = S.range.map(String);
  ranged();
});
