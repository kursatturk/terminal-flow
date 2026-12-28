/** The time ruler under every analytical view: total occupancy, alerts, playhead and heatmap range. */
import { $, clock, hideTip, showTip, stepAt, svg } from './util.js';
import { S, changed, on, results, setTime } from './state.js';
import { isPlaying, seek, togglePlay } from './stage.js';
import { timeTicks } from './charts.js';

const dock = $('#dock');
const track = $('#dock-track');
let head = null;
let position = () => 0;
let rangeMode = false;

export function goTo(time) { setTime(time); seek(S.time); }

export function setRangeMode(value) { rangeMode = value; render(); }

function render() {
  const data = results();
  dock.hidden = !data || document.body.dataset.view === 'method';
  document.querySelector('.shell').classList.toggle('docked', !dock.hidden);
  if (dock.hidden) return;
  const { start, end } = data.time;
  const width = track.clientWidth;
  const height = 92;
  if (!width) return;
  const base = 62;
  const top = Math.max(1, data.combined.peak);
  position = (t) => ((t - start) / Math.max(end - start, 1e-6)) * width;
  const y = (v) => base - (v / top) * 40;
  const root = svg('svg', { class: 'chart', width, height, 'aria-hidden': 'true' });
  let d = `M0,${base}`;
  data.combined.occupancy.forEach(([t, v]) => { d += `H${position(t)}V${y(v)}`; });
  root.append(svg('path', { d: `${d}H${width}V${base}Z`, fill: 'var(--blue-soft)', 'fill-opacity': 0.45 }));
  data.congestion.forEach((c) => root.append(svg('rect', { x: position(c.start), y: base + 2,
    width: Math.max(3, position(c.end) - position(c.start)), height: 4, fill: 'var(--amber)' })));
  root.append(svg('line', { class: 'axis', x1: 0, x2: width, y1: base, y2: base }));
  for (const t of timeTicks(start, end, width, 70)) {
    const x = position(t);
    root.append(svg('line', { class: 'axis', x1: x, x2: x, y1: base, y2: base + 9 }),
      svg('text', { x: Math.min(width - 12, Math.max(12, x)), y: base + 22, 'text-anchor': 'middle' }, clock(t, 0)));
  }
  root.append(svg('text', { x: 0, y: 14 }, rangeMode ? 'Drag to choose the time range of the heatmap' : data.zones.length ? `People in any zone, peak ${data.combined.peak}` : 'Add a zone to see occupancy'));
  if (rangeMode && S.range) {
    const [a, b] = S.range.map(position);
    root.append(svg('rect', { x: 0, y: 20, width: a, height: 42, fill: '#fff', 'fill-opacity': 0.78 }),
      svg('rect', { x: b, y: 20, width: Math.max(0, width - b), height: 42, fill: '#fff', 'fill-opacity': 0.78 }),
      svg('rect', { x: a, y: 20, width: Math.max(1, b - a), height: 42, fill: 'none', stroke: 'var(--blue)', 'stroke-width': 1.5 }));
  }
  head = svg('g', {}, svg('line', { y1: 18, y2: base + 8, stroke: 'var(--ink)', 'stroke-width': 2 }),
    svg('path', { d: 'M-6,12H6V17L0,23L-6,17Z', fill: 'var(--ink)' }));
  if (!rangeMode) root.append(head);
  $('#dock-play').disabled = rangeMode;
  track.replaceChildren(root);
  $('#dock-end').textContent = `of ${clock(end)}`;
  track.setAttribute('aria-valuemin', start);
  track.setAttribute('aria-valuemax', end);
  move();
}

function move() {
  if (!results() || !head) return;
  $('#dock-now').textContent = rangeMode ? clock(S.range[1] - S.range[0]) : clock(S.time);
  head.setAttribute('transform', `translate(${position(S.time)},0)`);
  track.setAttribute('aria-valuenow', S.time);
  track.setAttribute('aria-valuetext', clock(S.time));
}

const timeAt = (event) => {
  const box = track.getBoundingClientRect();
  const { start, end } = results().time;
  return start + Math.min(1, Math.max(0, (event.clientX - box.left) / box.width)) * (end - start);
};
let held = false;
let anchor = 0;
function drag(t) {
  if (!rangeMode) { goTo(t); return; }
  if (Math.abs(t - anchor) < 0.5) return;
  S.range = [Math.min(anchor, t), Math.max(anchor, t)];
  changed('range-picked');
}
track.addEventListener('pointerdown', (event) => { held = true; anchor = timeAt(event); track.setPointerCapture(event.pointerId); drag(anchor); });
track.addEventListener('pointermove', (event) => {
  const t = timeAt(event);
  if (held) drag(t);
  showTip(event, `${clock(t)}\nIn any zone: ${stepAt(results().combined.occupancy, t)}`);
});
track.addEventListener('pointerup', () => { held = false; });
track.addEventListener('pointercancel', () => { held = false; });
track.addEventListener('pointerleave', hideTip);
track.addEventListener('keydown', (event) => {
  if (rangeMode) return;  // the range has its own sliders
  const step = { ArrowLeft: -1, ArrowRight: 1, PageDown: -10, PageUp: 10 }[event.key];
  const { start, end } = results().time;
  if (step) goTo(S.time + step);
  else if (event.key === 'Home') goTo(start);
  else if (event.key === 'End') goTo(end);
  else return;
  event.preventDefault();
});
$('#dock-play').addEventListener('click', togglePlay);
document.addEventListener('keydown', (event) => {
  if (event.key !== ' ' || dock.hidden || rangeMode || event.target.closest('button, a, input, select, summary, [role=button]')) return;
  event.preventDefault();
  togglePlay();
});
new ResizeObserver(render).observe(track);
on('time', move);
on('range', render);
on('analysis', render);
on('view', render);
on('playing', () => {
  $('#dock-play use').setAttribute('href', isPlaying() ? '#i-pause' : '#i-play');
  $('#dock-play').setAttribute('aria-label', isPlaying() ? 'Pause' : 'Play');
});
