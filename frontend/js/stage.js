/** The video stage: picture, playback, overlays and the polygon zone editor. */
import { api, el, stepAt, svg, zoneColor } from './util.js';
import { S, changed, frameAt, results, setTime, showsAnalysis } from './state.js';

const TRAIL_S = 2;
export const MAX_ZONES = 8;
export const show = { boxes: true, trails: true, zones: true };

const image = el('img', { alt: 'First frame of the video', draggable: false });
const video = el('video', { muted: true, playsInline: true, preload: 'auto' });
const canvas = el('canvas');
const layer = svg('svg', { role: 'group', 'aria-label': 'Zones' });
export const stage = el('div', { class: 'stage' }, image, video, canvas, layer);

let editable = false;
let draft = null;      // vertices of the zone being drawn
let pointer = null;    // rubber band end while drawing
let drag = null;
let message = () => {};

// Placement ---------------------------------------------------------------

/** Put the stage into a container. The same player is reused by several views. */
export function mount(container, { editor = false, onMessage = () => {}, maxHeight = '64vh' } = {}) {
  editable = editor;
  message = onMessage;
  draft = null;
  const { width, height } = S.video.info;
  stage.style.aspectRatio = `${width} / ${height}`;
  stage.style.maxWidth = `calc(${maxHeight} * ${width / height})`;
  layer.setAttribute('viewBox', `0 0 ${width} ${height}`);
  container.replaceChildren(stage);
  refresh();
}

/** Load the right picture or preview video for the current state. */
export function refresh() {
  if (!S.video) return;
  const frame = `/api/videos/${S.video.id}/frame`;
  if (!image.src.endsWith(frame)) image.src = frame;
  const playing = showsAnalysis();
  const source = playing ? `/api/analyses/${S.analysis.id}/preview` : '';
  if (playing && !video.src.endsWith(source)) {
    video.src = source;
    video.addEventListener('loadeddata', () => seek(S.time), { once: true });
  }
  if (!playing && video.src) {
    video.pause();
    video.removeAttribute('src');
    video.load();
  }
  video.hidden = !playing;
  image.hidden = playing;
  draw();
}

new ResizeObserver(() => draw()).observe(stage);

// Playback ----------------------------------------------------------------

const fps = () => S.analysis.run.preview_fps;
export const isPlaying = () => !video.paused && !video.ended;

export function togglePlay() {
  if (!showsAnalysis()) return;
  if (isPlaying()) { video.pause(); return; }
  if (S.time >= results().time.end - 0.05) seek(0);
  video.play().catch(() => {});
}

export function setSpeed(rate) { video.playbackRate = rate; video.defaultPlaybackRate = rate; }

export function seek(time) {
  if (video.src && video.readyState) video.currentTime = (frameAt(time) + 0.5) / fps();
}

// The preview holds one picture per analysed frame, so its position gives the
// frame number, and the frame number gives the true video time.
function follow() {
  if (!isPlaying()) return;
  const index = Math.min(S.tracks.times.length - 1, Math.floor(video.currentTime * fps() + 1e-3));
  if (S.tracks.times[index] !== S.time) setTime(S.tracks.times[index]);
  requestAnimationFrame(follow);
}
video.addEventListener('play', () => { changed('playing'); requestAnimationFrame(follow); });
video.addEventListener('pause', () => changed('playing'));
video.addEventListener('ended', () => { setTime(results().time.end); changed('playing'); });

// Drawing -----------------------------------------------------------------

export function draw() {
  if (!stage.isConnected || !S.video) return;
  drawPeople();
  drawZones();
}

function drawPeople() {
  const ratio = devicePixelRatio || 1;
  const width = Math.round(stage.clientWidth * ratio);
  const height = Math.round(stage.clientHeight * ratio);
  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
  const g = canvas.getContext('2d');
  g.clearRect(0, 0, width, height);
  if (!showsAnalysis() || !S.frames.length) return;
  const sx = width / 1000;
  const sy = height / 1000;
  const frame = frameAt(S.time);
  const now = S.tracks.times[frame];
  g.lineJoin = 'round';
  g.font = `${11 * ratio}px B612, sans-serif`;
  g.textBaseline = 'middle';
  for (const { track, index } of S.frames[frame]) {
    const [, x1, y1, x2, y2] = track.rows[index];
    if (show.trails) {
      g.beginPath();
      for (let i = index; i >= 0 && now - S.tracks.times[track.rows[i][0]] <= TRAIL_S; i -= 1) {
        const r = track.rows[i];
        g.lineTo(((r[1] + r[3]) / 2) * sx, r[4] * sy);
      }
      g.strokeStyle = 'rgba(14,31,61,.75)'; g.lineWidth = 4 * ratio; g.stroke();
      g.strokeStyle = '#fff'; g.lineWidth = 2 * ratio; g.stroke();
      g.beginPath(); g.arc(((x1 + x2) / 2) * sx, y2 * sy, 3.5 * ratio, 0, 7);
      g.fillStyle = '#fff'; g.fill(); g.strokeStyle = '#0e1f3d'; g.lineWidth = 1.5 * ratio; g.stroke();
    }
    if (show.boxes) {
      g.strokeStyle = 'rgba(14,31,61,.6)'; g.lineWidth = 3 * ratio;
      g.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy);
      g.strokeStyle = '#fff'; g.lineWidth = 1.3 * ratio;
      g.strokeRect(x1 * sx, y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy);
      if (stage.clientWidth < 560) continue;  // numbers would cover the people
      const text = String(track.id);
      const w = g.measureText(text).width + 8 * ratio;
      const top = Math.max(0, y1 * sy - 15 * ratio);
      g.fillStyle = '#0e1f3d'; g.fillRect(x1 * sx, top, w, 15 * ratio);
      g.fillStyle = '#fff'; g.fillText(text, x1 * sx + 4 * ratio, top + 8 * ratio);
    }
  }
}

const unit = () => S.video.info.width / Math.max(1, stage.clientWidth);  // video pixels per screen pixel
const toVideo = ([x, y]) => [x * S.video.info.width, y * S.video.info.height];

function drawZones() {
  const u = unit();
  const { width, height } = S.video.info;
  const nodes = [];
  stage.classList.toggle('drawing', Boolean(draft));
  if (show.zones || editable) {
    for (const zone of S.zones) {
      const selected = editable && zone.id === S.selected && !draft;
      const points = zone.points.map(toVideo);
      const color = zoneColor(zone);
      nodes.push(svg('polygon', {
        points: points.join(' '), fill: color, 'fill-opacity': selected ? 0.3 : 0.16, stroke: color,
        'stroke-width': (selected ? 3 : 2) * u, 'stroke-linejoin': 'round', 'data-zone': zone.id,
        class: `zone-shape${selected ? ' selected' : ''}`, 'pointer-events': editable && !draft ? 'all' : 'none',
      }));
      nodes.push(zoneLabel(zone, points, u, width, height));
      if (selected) nodes.push(...handles(zone, points, u));
    }
  }
  if (draft) {
    const points = [...draft, ...(pointer ? [pointer] : [])].map(toVideo);
    nodes.push(svg('polyline', { points: points.join(' '), fill: 'rgba(27,95,196,.18)', stroke: '#fff', 'stroke-width': 4 * u }),
      svg('polyline', { points: points.join(' '), fill: 'none', stroke: '#1b5fc4', 'stroke-width': 2 * u }));
    draft.map(toVideo).forEach(([x, y], i) => nodes.push(svg('circle', {
      cx: x, cy: y, r: (i === 0 && draft.length > 2 ? 7 : 4.5) * u, fill: i === 0 ? '#1b5fc4' : '#fff',
      stroke: i === 0 ? '#fff' : '#1b5fc4', 'stroke-width': 2 * u })));
  }
  const focused = layer.contains(document.activeElement) ? document.activeElement.dataset.vertex : null;
  layer.replaceChildren(...nodes);
  if (focused !== null && focused !== undefined) layer.querySelector(`[data-vertex="${focused}"]`)?.focus();
}

function zoneLabel(zone, points, u, width, height) {
  const top = points.reduce((a, b) => (b[1] < a[1] ? b : a));
  const live = showsAnalysis() && !S.stale ? results().zones.find((z) => z.id === zone.id) : null;
  const count = live && stepAt(live.occupancy, S.time);
  // A small picture has no room for names. The table beside it uses the same colours.
  const text = !live ? zone.name : stage.clientWidth < 560 ? String(count) : `${zone.name}  ${count}`;
  const w = (text.length * 6.9 + 12) * u;
  const x = Math.max(0, Math.min(width - w, top[0]));
  const y = Math.max(0, Math.min(height - 18 * u, top[1]));
  return svg('g', { 'pointer-events': 'none' },
    svg('rect', { x, y, width: w, height: 18 * u, fill: zoneColor(zone) }),
    svg('text', { x: x + 6 * u, y: y + 13 * u, fill: '#fff', 'font-size': 11.5 * u, style: 'white-space:pre' }, text));
}

function handles(zone, points, u) {
  const nodes = [];
  points.forEach(([x, y], i) => {
    const [nx, ny] = points[(i + 1) % points.length];
    nodes.push(svg('circle', { class: 'handle', cx: (x + nx) / 2, cy: (y + ny) / 2, r: 4 * u, fill: zoneColor(zone),
      stroke: '#fff', 'stroke-width': 1.5 * u, 'data-insert': i + 1, 'pointer-events': 'all' }));
  });
  points.forEach(([x, y], i) => nodes.push(svg('circle', { class: 'handle', cx: x, cy: y, r: 6 * u, fill: '#fff',
    stroke: zoneColor(zone), 'stroke-width': 2.5 * u, 'data-vertex': i, tabindex: 0, 'pointer-events': 'all',
    role: 'button', 'aria-label': `Vertex ${i + 1} of ${zone.name}. Arrow keys move it, Delete removes it.` })));
  return nodes;
}

// Zone editor -------------------------------------------------------------

const clamp = (v) => Math.min(1, Math.max(0, v));
const place = (event) => {
  const box = stage.getBoundingClientRect();
  return [clamp((event.clientX - box.left) / box.width), clamp((event.clientY - box.top) / box.height)];
};
const near = (a, b, pixels) => Math.hypot((a[0] - b[0]) * stage.clientWidth, (a[1] - b[1]) * stage.clientHeight) < pixels;
const selectedZone = () => S.zones.find((z) => z.id === S.selected);

/** Whether any two edges of a polygon cross. The server checks again before it uses a zone. */
export function crosses(p) {
  const side = (a, b, c) => Math.sign((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
  for (let i = 0; i < p.length; i += 1) {
    for (let j = i + 2; j < p.length; j += 1) {
      if (i === 0 && j === p.length - 1) continue;
      const [a, b, c, d] = [p[i], p[i + 1], p[j], p[(j + 1) % p.length]];
      if (side(a, b, c) !== side(a, b, d) && side(c, d, a) !== side(c, d, b)) return true;
    }
  }
  return false;
}
const area = (p) => Math.abs(p.reduce((sum, [x, y], i) => {
  const [nx, ny] = p[(i + 1) % p.length];
  return sum + x * ny - nx * y;
}, 0)) / 2;

function problem(points) {
  if (points.length < 3) return 'A zone needs at least three vertices.';
  if (crosses(points)) return 'The outline would cross itself, so the change was undone.';
  if (area(points) < 0.0005) return 'The zone would be too small to measure, so the change was undone.';
  return null;
}

export function startDrawing() {
  if (S.zones.length >= MAX_ZONES) { message(`At most ${MAX_ZONES} zones are supported.`); return; }
  video.pause();
  draft = [];
  pointer = null;
  S.selected = null;
  changed('zones');
}
export const isDrawing = () => draft !== null;
export function stopDrawing() { draft = null; pointer = null; changed('zones'); }

function finish() {
  const fault = problem(draft);
  if (fault) { message(fault.replace('would cross itself, so the change was undone', 'crosses itself. Remove the last vertex with Backspace').replace('would be too small to measure, so the change was undone', 'is too small to measure. Add vertices further apart')); return; }
  const free = [...Array(MAX_ZONES).keys()].find((c) => !S.zones.some((z) => z.color === c));
  let n = 1;
  while (S.zones.some((z) => z.id === `z${n}` || z.name === `Zone ${n}`)) n += 1;
  const zone = { id: `z${n}`, name: `Zone ${n}`, capacity: 5, color: free, points: draft };
  S.zones = [...S.zones, zone];
  S.selected = zone.id;
  draft = null;
  edited();
  message('');
  changed('zone-added');
}

export function edited() {
  if (showsAnalysis()) S.stale = true;
  changed('zones');
}

stage.addEventListener('pointerdown', (event) => {
  if (!editable || event.button !== 0) return;
  const at = place(event);
  if (draft) {
    if (draft.length > 2 && near(at, draft[0], 14)) finish();
    else if (!draft.length || !near(at, draft.at(-1), 4)) { draft.push(at); message(''); drawZones(); }
    return;
  }
  const { vertex, insert, zone: id } = event.target.dataset;
  const zone = selectedZone();
  if (zone && (vertex !== undefined || insert !== undefined)) {
    const before = zone.points;
    const index = Number(vertex ?? insert);
    if (insert !== undefined) zone.points = [...before.slice(0, index), at, ...before.slice(index)];
    drag = { kind: 'vertex', zone, index, before, moved: insert !== undefined };
  } else if (id) {
    if (id !== S.selected) { S.selected = id; changed('zones'); }
    const target = selectedZone();
    drag = { kind: 'zone', zone: target, before: target.points, from: at, moved: false };
  } else if (S.selected) {
    S.selected = null;
    changed('zones');
    return;
  }
  if (drag) stage.setPointerCapture(event.pointerId);
});

stage.addEventListener('pointermove', (event) => {
  if (draft) { pointer = place(event); drawZones(); return; }
  if (!drag) return;
  const at = place(event);
  if (drag.kind === 'vertex') {
    drag.zone.points = drag.zone.points.map((p, i) => (i === drag.index ? at : p));
  } else {
    const limit = (axis) => {
      const values = drag.before.map((p) => p[axis]);
      return Math.min(1 - Math.max(...values), Math.max(-Math.min(...values), at[axis] - drag.from[axis]));
    };
    const [dx, dy] = [limit(0), limit(1)];
    if (!drag.moved && Math.hypot(dx * stage.clientWidth, dy * stage.clientHeight) < 3) return;
    drag.zone.points = drag.before.map(([x, y]) => [x + dx, y + dy]);
  }
  drag.moved = true;
  drawZones();
});

function drop() {
  if (!drag) return;
  const { zone, before, moved } = drag;
  drag = null;
  if (!moved) return;
  const fault = problem(zone.points);
  if (fault) { zone.points = before; message(fault); drawZones(); return; }
  message('');
  edited();
}
stage.addEventListener('pointerup', drop);
stage.addEventListener('pointercancel', drop);
stage.addEventListener('dblclick', (event) => {
  if (draft) { finish(); return; }
  if (editable && event.target.dataset.vertex !== undefined) removeVertex(Number(event.target.dataset.vertex));
});

function removeVertex(index) {
  const zone = selectedZone();
  const points = zone.points.filter((_, i) => i !== index);
  const fault = problem(points);
  if (fault) { message(fault); return; }
  zone.points = points;
  edited();
}

document.addEventListener('keydown', (event) => {
  if (!editable || !stage.isConnected || event.target.closest('input, select, textarea')) return;
  if (draft) {
    if (event.key === 'Enter') { event.preventDefault(); finish(); }
    else if (event.key === 'Escape') { message(''); stopDrawing(); }
    else if (event.key === 'Backspace') { event.preventDefault(); draft.pop(); drawZones(); }
    return;
  }
  const index = event.target.dataset?.vertex;
  if (index === undefined) return;
  if (event.key === 'Delete' || event.key === 'Backspace') { event.preventDefault(); removeVertex(Number(index)); return; }
  const move = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
  if (!move) return;
  event.preventDefault();
  const zone = selectedZone();
  const step = event.shiftKey ? 10 : 2;
  const points = zone.points.map(([x, y], i) => (i === Number(index)
    ? [clamp(x + (move[0] * step) / stage.clientWidth), clamp(y + (move[1] * step) / stage.clientHeight)] : [x, y]));
  const fault = problem(points);
  if (fault) { message(fault); return; }
  zone.points = points;
  edited();
});

/** Send edited zones and rules to the server and use the new results. */
export async function recompute() {
  return api(`analyses/${S.analysis.id}/zones`, { method: 'PUT', json: { zones: S.zones, rules: S.rules } });
}
