import { clock, el, plural, secs, svg, tipped, zoneColor, zoneName } from './util.js';
import { S, frameAt, on, results, zoneById } from './state.js';
import { rateChart } from './charts.js';
import { goTo } from './dock.js';

let mode = 'moves';
let rateZone = null;
let picture = null;
let people = null;
let crop = null;   // part of the picture that is shown, in video pixels

export const title = () => 'Passenger Flow';
export function subtitle() {
  const moves = results().transitions;
  const confirmed = moves.filter((t) => t.confirmed).length;
  return `${S.analysis.title}. ${plural(confirmed, 'observed move')} between zones, ${moves.length - confirmed} not confirmed. Tracked people can be passengers, staff or visitors.`;
}

export function render(container) {
  const data = results();
  if (!data.zones.some((z) => z.id === rateZone)) rateZone = data.zones[0]?.id;
  crop = cropToZones(data.zones, S.analysis.run.width, S.analysis.run.height);
  picture = el('div', { class: 'stage plain', style: `aspect-ratio:${crop.w}/${crop.h};max-width:calc(60vh * ${crop.w / crop.h})` });
  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': 'Overlay' }, [['moves', 'Moves between zones'], ['paths', 'Trajectories']].map(([key, text]) => el('button', { type: 'button', 'aria-pressed': String(mode === key), onclick: (e) => {
    mode = key; seg.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b === e.target))); paint();
  } }, text)));
  const rates = el('div');
  const drawRates = () => { const zone = zoneById(rateZone); rates.replaceChildren(rateChart(data, zone, goTo), el('p', { class: 'muted small' }, `${zone.stats.entries} entries (${zone.rates.entries_per_min.toFixed(1)} per min) and ${zone.stats.exits} exits (${zone.rates.exits_per_min.toFixed(1)} per min) over ${secs(data.time.end - data.time.start)}.`)); };
  if (rateZone) drawRates();
  container.replaceChildren(el('div', { class: 'stack' },
    el('div', { class: 'cols wide-left' },
      el('div', { class: 'stack' }, el('section', { class: 'panel' }, el('div', { class: 'stage-wrap' }, picture), el('div', { class: 'stage-bar' }, seg, el('span', { class: 'muted small', id: 'flow-hint' }))),
      el('section', { class: 'panel' }, el('header', {}, el('h2', {}, `Entries and exits per ${data.rate_bin_s} s`),
        rateZone && el('select', { style: 'width:auto', 'aria-label': 'Zone', onchange: (e) => { rateZone = e.target.value; drawRates(); } }, data.zones.map((z) => el('option', { value: z.id, selected: z.id === rateZone }, z.name)))),
      el('div', { class: 'body' }, el('div', { class: 'legend', style: 'margin-bottom:8px' }, el('span', {}, el('i', { class: 'swatch', style: 'background:var(--ink)' }), 'Entries, above the axis'), el('span', {}, el('i', { class: 'swatch', style: 'background:var(--blue-soft)' }), 'Exits, below the axis')), rates))),
      el('div', { class: 'stack' },
        el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Transition matrix')), matrix(data)),
        el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Direction between zones')), pairs(data)),
        el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Most frequent paths')), paths(data)))),
    events(data)));
  paint();
}

// Picture -----------------------------------------------------------------

/** The zones with a margin. A wide shot often has a large ceiling and little floor. */
function cropToZones(zones, W, H) {
  const xs = zones.flatMap((z) => z.points.map((p) => p[0] * W));
  const ys = zones.flatMap((z) => z.points.map((p) => p[1] * H));
  const [left, right, top, bottom] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  const w = Math.min(W, Math.max((right - left) * 1.12, (bottom - top) * 1.25 * 1.3));
  const h = Math.min(H, Math.max((bottom - top) * 1.25, w / 2));
  const x = Math.min(W - w, Math.max(0, (left + right - w) / 2));
  const y = Math.min(H - h, Math.max(0, bottom + (h - (bottom - top)) * 0.35 - h));
  return { x, y, w, h };
}

function centre(points) {
  let [x, y, twice] = [0, 0, 0];
  points.forEach(([ax, ay], i) => {
    const [bx, by] = points[(i + 1) % points.length];
    const cross = ax * by - bx * ay;
    twice += cross; x += (ax + bx) * cross; y += (ay + by) * cross;
  });
  return [x / (3 * twice), y / (3 * twice)];
}

function paint() {
  if (!picture) return;
  const { width: W, height: H } = S.analysis.run;
  const data = results();
  const root = svg('svg', { viewBox: `${crop.x} ${crop.y} ${crop.w} ${crop.h}`, role: 'img', 'aria-label': mode === 'moves' ? 'Arrows between zones. The counts are in the transition matrix.' : 'Paths of all tracks' });
  people = null;
  root.append(svg('image', { href: `/api/analyses/${S.analysis.id}/reference`, width: W, height: H, preserveAspectRatio: 'none' }));
  picture.replaceChildren(root);
  const u = crop.w / Math.max(1, picture.clientWidth || 800);
  for (const zone of data.zones) {
    root.append(svg('polygon', { points: zone.points.map(([x, y]) => `${x * W},${y * H}`).join(' '), fill: zoneColor(zone), 'fill-opacity': mode === 'moves' ? 0.22 : 0.1, stroke: zoneColor(zone), 'stroke-width': 1.5 * u }));
  }
  if (mode === 'moves') moves(root, data, W, H, u); else trajectories(root, W, H, u);
  const hint = document.getElementById('flow-hint');
  if (hint) hint.textContent = mode === 'moves' ? 'Arrow width follows the number of observed moves.' : S.highlight ? `Track ${S.highlight} is highlighted. A hollow dot marks its start.` : 'Hover a path for details. A hollow dot marks the start.';
}

function moves(root, data, W, H, u) {
  const centres = Object.fromEntries(data.zones.map((z) => { const [x, y] = centre(z.points); return [z.id, [x * W, y * H]]; }));
  const top = Math.max(1, ...data.ranked.map((r) => r.count));
  const labels = [];
  const plates = data.zones.map((zone) => {
    const [x, y] = zone.points.map(([px, py]) => [px * W, py * H]).reduce((a, b) => (b[1] < a[1] ? b : a));
    const w = (zone.name.length * 6.9 + 12) * u;
    return { zone, x: Math.max(crop.x, Math.min(crop.x + crop.w - w, x)), y, w, h: 18 * u };
  });
  // In a flat zone the name would hide the arrowheads, so the arrows meet beside it.
  for (const r of plates) {
    const c = centres[r.zone.id];
    if (c[1] < r.y + r.h + 14 * u && c[0] > r.x && c[0] < r.x + r.w + 16 * u) c[0] = r.x + r.w + 16 * u;
  }
  for (const { from, to, count } of data.ranked) {
    const [x1, y1] = centres[from];
    const [x2, y2] = centres[to];
    const length = Math.hypot(x2 - x1, y2 - y1) || 1;
    const [nx, ny] = [-(y2 - y1) / length, (x2 - x1) / length];
    const bend = Math.min(46 * u, Math.max(26 * u, length * 0.28));
    const width = (2 + 7 * (count / top)) * u;
    const [cx, cy] = [(x1 + x2) / 2 + nx * bend * 1.6, (y1 + y2) / 2 + ny * bend * 1.6];
    const start = [x1 + nx * 9 * u, y1 + ny * 9 * u];
    const angle = Math.atan2(y2 + ny * 9 * u - cy, x2 + nx * 9 * u - cx);
    const head = width * 0.9 + 6 * u;
    const end = [x2 + nx * 9 * u, y2 + ny * 9 * u];
    const neck = [end[0] - Math.cos(angle) * head, end[1] - Math.sin(angle) * head];
    const side = [Math.sin(angle) * (width / 2 + 4 * u), -Math.cos(angle) * (width / 2 + 4 * u)];
    const line = `M${start}Q${cx},${cy} ${neck}`;
    const tipPath = `M${end}L${neck[0] + side[0]},${neck[1] + side[1]}L${neck[0] - side[0]},${neck[1] - side[1]}Z`;
    const text = `${zoneById(from).name} to ${zoneById(to).name}: ${plural(count, 'observed move')}`;
    root.append(tipped(svg('g', {},
      svg('path', { d: line, fill: 'none', stroke: '#fff', 'stroke-width': width + 3 * u, 'stroke-linecap': 'round' }),
      svg('path', { d: tipPath, fill: '#0e1f3d', stroke: '#fff', 'stroke-width': 1.5 * u }),
      svg('path', { d: line, fill: 'none', stroke: '#0e1f3d', 'stroke-width': width, 'stroke-linecap': 'round' })), text));
    // Slide the count along the arrow when it would cover a zone name.
    const along = (t) => [0, 1].map((i) => (1 - t) ** 2 * start[i] + 2 * t * (1 - t) * [cx, cy][i] + t * t * neck[i]);
    const free = ([px, py]) => plates.every((r) => px < r.x - 12 * u || px > r.x + r.w + 12 * u || py < r.y - 12 * u || py > r.y + r.h + 12 * u);
    const [lx, ly] = along([0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8].find((t) => free(along(t))) ?? 0.5);
    labels.push(svg('g', { 'pointer-events': 'none' }, svg('circle', { cx: lx, cy: ly, r: 11 * u, fill: '#fff', stroke: '#0e1f3d', 'stroke-width': 1.5 * u }),
      svg('text', { x: lx, y: ly + 4.2 * u, 'text-anchor': 'middle', 'font-size': 12 * u, 'font-weight': 700, fill: '#0e1f3d' }, String(count))));
  }
  for (const { zone, x, y, w, h } of plates) {
    root.append(svg('rect', { x, y, width: w, height: h, fill: zoneColor(zone) }), svg('text', { x: x + 6 * u, y: y + 13 * u, 'font-size': 11.5 * u, fill: '#fff' }, zone.name));
  }
  root.append(...labels);
  if (!data.ranked.length) root.append(svg('text', { x: crop.x + crop.w / 2, y: crop.y + crop.h / 2, 'text-anchor': 'middle', 'font-size': 15 * u, fill: '#0e1f3d' }, 'No moves between zones were observed'));
}

function trajectories(root, W, H, u) {
  const tracks = [...S.tracks.tracks].sort((a, b) => (a.id === S.highlight) - (b.id === S.highlight));
  for (const track of tracks) {
    const points = track.rows.map((r) => [((r[1] + r[3]) / 2000) * W, (r[4] / 1000) * H]);
    const chosen = track.id === S.highlight;
    const faded = S.highlight && !chosen;
    const from = S.tracks.times[track.rows[0][0]];
    const to = S.tracks.times[track.rows.at(-1)[0]];
    const line = points.join(' ');
    root.append(tipped(svg('g', { opacity: faded ? 0.18 : 1, style: 'cursor:pointer', onclick: () => { S.highlight = chosen ? null : track.id; goTo(from); paint(); } },
      svg('polyline', { points: line, fill: 'none', stroke: 'transparent', 'stroke-width': 12 * u }),
      svg('polyline', { points: line, fill: 'none', stroke: '#fff', 'stroke-width': (chosen ? 6 : 3.5) * u, 'stroke-linejoin': 'round' }),
      svg('polyline', { points: line, fill: 'none', stroke: '#1b5fc4', 'stroke-width': (chosen ? 3.5 : 1.7) * u, 'stroke-linejoin': 'round' }),
      svg('circle', { cx: points[0][0], cy: points[0][1], r: 3.5 * u, fill: '#fff', stroke: '#1b5fc4', 'stroke-width': 1.7 * u }),
      svg('circle', { cx: points.at(-1)[0], cy: points.at(-1)[1], r: 3.5 * u, fill: '#1b5fc4', stroke: '#fff', 'stroke-width': u })),
    `Track ${track.id}\n${clock(from)} to ${clock(to)}`));
  }
  people = svg('g', { 'pointer-events': 'none' });
  root.append(people);
  position(W, H, u);
}

/** People at the playhead, so that playback shows them moving along their paths. */
function position(W, H, u) {
  people.replaceChildren(...S.frames[frameAt(S.time)].map(({ track, index }) => {
    const [, x1, , x2, y2] = track.rows[index];
    const [x, y] = [((x1 + x2) / 2000) * W, (y2 / 1000) * H];
    return svg('g', {}, svg('circle', { cx: x, cy: y, r: 9 * u, fill: '#0e1f3d', stroke: '#fff', 'stroke-width': 2 * u }),
      svg('text', { x, y: y + 3.6 * u, 'text-anchor': 'middle', 'font-size': 10 * u, 'font-weight': 700, fill: '#fff' }, String(track.id)));
  }));
}

// Tables ------------------------------------------------------------------

const SHADES = ['#f3f5f8', '#cfe0f6', '#a4c4ee', '#6f9fe0', '#3a76cd', '#1b4f9f'];

function matrix(data) {
  if (data.zones.length < 2) return el('p', { class: 'empty' }, 'Add a second zone to see movement between zones.');
  const top = Math.max(1, ...data.matrix.flat());
  return el('div', { class: 'body table-wrap' }, el('table', { class: 'matrix' },
    el('thead', {}, el('tr', {}, el('th', {}, 'From, to'), data.zones.map((z) => el('th', { class: 'col', scope: 'col' }, z.name)))),
    el('tbody', {}, data.zones.map((from, i) => el('tr', {}, el('th', { scope: 'row' }, from.name), data.zones.map((to, j) => {
      const count = data.matrix[i][j];
      const shade = i === j ? 0 : Math.ceil((count / top) * 5);
      return el('td', { class: 'cell', style: `background:${i === j ? 'transparent' : SHADES[shade]};color:${shade > 3 ? '#fff' : 'inherit'}` }, i === j ? '' : String(count));
    }))))), el('p', { class: 'muted small', style: 'margin-top:8px' }, 'A move counts when the same track was seen leaving one zone and entering another within 10 s.'));
}

function pairs(data) {
  if (!data.pairs.length) return el('p', { class: 'empty' }, 'No moves between zones were observed.');
  return el('table', {}, el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'First zone to second'), ['There', 'Back', 'Net'].map((t) => el('th', { scope: 'col', class: 'num' }, t)))),
    el('tbody', {}, data.pairs.map((p) => el('tr', {}, el('td', {}, el('div', {}, zoneName(zoneById(p.a))), el('div', {}, zoneName(zoneById(p.b)))),
      el('td', { class: 'num' }, String(p.a_to_b)), el('td', { class: 'num' }, String(p.b_to_a)), el('td', { class: 'num' }, p.net > 0 ? `+${p.net}` : String(p.net).replace('-', '−'))))));
}

function paths(data) {
  if (!data.paths.length) return el('p', { class: 'empty' }, 'No complete paths were observed.');
  return el('table', {}, el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'Zones in order'), el('th', { scope: 'col', class: 'num' }, 'Tracks'))),
    el('tbody', {}, data.paths.slice(0, 5).map((p) => el('tr', {}, el('td', {}, el('div', { style: 'display:flex;flex-wrap:wrap;gap:2px 14px' }, p.zones.map((id, i) => el('span', {}, `${i + 1}. `, zoneName(zoneById(id)))))), el('td', { class: 'num' }, String(p.count))))));
}

function events(data) {
  const kinds = { all: 'All records', entry: 'Entries', exit: 'Exits', move: 'Moves' };
  const all = [...data.events.map((e) => ({ time: e.time, kind: e.event, track: e.track, a: e.zone, note: e.in_gap ? 'During a detection gap' : '' })),
    ...data.transitions.map((t) => ({ time: t.arrived, kind: 'move', track: t.track, a: t.from, b: t.to, note: t.confirmed ? (t.between_s < 0.05 ? '' : `${secs(t.between_s)} between the zones`) : `Not confirmed. ${t.note}` }))].sort((x, y) => x.time - y.time);
  const body = el('tbody');
  const count = el('span', { class: 'muted small' });
  const fill = (kind) => {
    const rows = all.filter((e) => kind === 'all' || e.kind === kind);
    count.textContent = plural(rows.length, 'record');
    body.replaceChildren(...rows.slice(0, 1000).map((e) => el('tr', { class: 'go', onclick: (event) => {
      S.highlight = e.track; mode = 'paths'; goTo(e.time);
      body.querySelectorAll('.on').forEach((r) => r.classList.remove('on'));
      event.currentTarget.classList.add('on');
      picture.closest('.panel').querySelectorAll('.seg button').forEach((b, i) => b.setAttribute('aria-pressed', String(i === 1)));
      paint();
    } }, el('td', { class: 'num', style: 'text-align:left' }, el('button', { type: 'button', class: 'cell-link' }, clock(e.time, 2))), el('td', {}, { entry: 'Entry', exit: 'Exit', move: 'Move' }[e.kind]), el('td', {}, zoneName(zoneById(e.a)), e.b && el('span', {}, ' to ', zoneName(zoneById(e.b)))), el('td', { class: 'num' }, String(e.track)), el('td', { class: 'muted' }, e.note))));
  };
  fill('all');
  return el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Event records'), el('div', { style: 'display:flex;gap:14px;align-items:center' }, count, el('select', { style: 'width:auto', 'aria-label': 'Type of record', onchange: (e) => fill(e.target.value) }, Object.entries(kinds).map(([k, t]) => el('option', { value: k }, t))))),
    all.length ? el('div', { class: 'scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ['Time', 'Type', 'Zone'].map((t) => el('th', { scope: 'col' }, t)), el('th', { scope: 'col', class: 'num' }, 'Track'), el('th', { scope: 'col' }, 'Note'))), body)) : el('p', { class: 'empty' }, 'No entries or exits were observed.'));
}

on('time', () => {
  if (document.body.dataset.view !== 'flow' || !people) return;
  const { width, height } = S.analysis.run;
  position(width, height, crop.w / Math.max(1, picture.clientWidth));
});
on('resize', () => { if (document.body.dataset.view === 'flow') paint(); });
