/** SVG charts drawn from the results. No charting library is used. */
import { clock, el, hideTip, plural, secs, showTip, stepAt, svg, tipped, zoneColor } from './util.js';

const NICE = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];

/** Redraws a chart whenever its container changes width. */
export function responsive(render) {
  const box = el('div');
  let width = 0;
  new ResizeObserver(([entry]) => {
    const next = Math.floor(entry.contentRect.width);
    if (next && next !== width) { width = next; box.replaceChildren(render(width)); }
  }).observe(box);
  return box;
}

export function timeTicks(start, end, width, spacing = 80) {
  const step = NICE.find((s) => ((end - start) / s) * spacing <= width) || 3600;
  const ticks = [];
  for (let t = Math.ceil(start / step) * step; t <= end + 1e-6; t += step) ticks.push(t);
  return ticks;
}

function stepPath(series, end, x, y, close) {
  let d = '';
  series.forEach(([t, v], i) => { d += i ? `H${x(t)}V${y(v)}` : `M${x(t)},${y(v)}`; });
  d += `H${x(end)}`;
  return close ? `${d}V${y(0)}H${x(series[0][0])}Z` : d;
}

const countTicks = (top) => (top <= 4 ? [...Array(top + 1).keys()] : [0, Math.round(top / 2), top]);

/** One strip per zone on a shared time axis, with its alert level and alerts. */
export function occupancyStrips(results, onSeek) {
  const { start, end } = results.time;
  const cursors = [];
  const box = responsive((width) => {
    const left = 30;
    const right = 84;
    const rowHeight = 92;
    const plot = 54;
    const height = results.zones.length * rowHeight + 22;
    const x = (t) => left + ((t - start) / Math.max(end - start, 1e-6)) * (width - left - right);
    const root = svg('svg', { class: 'chart', width, height, role: 'img',
      'aria-label': 'Occupancy over time for each zone. The same values are in the table above and in the CSV export.' });
    cursors.length = 0;
    results.zones.forEach((zone, row) => {
      const { stats } = zone;
      const top = Math.max(stats.peak, stats.alert_level, 1) + 1;
      const base = row * rowHeight + 24 + plot;
      const y = (v) => base - (v / top) * plot;
      root.append(svg('rect', { x: left, y: row * rowHeight + 5, width: 10, height: 10, rx: 2, fill: zoneColor(zone) }),
        svg('text', { class: 'title', x: left + 16, y: row * rowHeight + 14 }, zone.name));
      for (const alert of results.congestion.filter((c) => c.zone === zone.id)) {
        const mark = svg('rect', { x: x(alert.start), y: base - plot, width: Math.max(2, x(alert.end) - x(alert.start)),
          height: plot, fill: alert.peak > zone.capacity ? 'var(--red)' : 'var(--amber)', 'fill-opacity': 0.2 });
        root.append(mark);
      }
      for (const v of countTicks(top - 1)) {
        root.append(svg('line', { class: v ? 'grid' : 'axis', x1: left, x2: width - right, y1: y(v), y2: y(v) }),
          svg('text', { x: left - 7, y: y(v) + 4, 'text-anchor': 'end' }, String(v)));
      }
      const level = stats.alert_level;
      root.append(svg('path', { d: stepPath(zone.occupancy, end, x, y, true), fill: zoneColor(zone), 'fill-opacity': 0.12 }),
        svg('line', { class: 'limit', x1: left, x2: width - right, y1: y(level), y2: y(level) }),
        svg('text', { x: width - right + 7, y: y(level) + 4 }, `Alert at ${level}`),
        svg('path', { d: stepPath(zone.occupancy, end, x, y, false), fill: 'none', stroke: zoneColor(zone), 'stroke-width': 2, 'stroke-linejoin': 'round' }));
      const cursor = svg('line', { class: 'cursor', y1: base - plot, y2: base });
      const dot = svg('circle', { r: 4, fill: zoneColor(zone), stroke: '#fff', 'stroke-width': 2 });
      root.append(cursor, dot);
      cursors.push((t) => {
        cursor.setAttribute('x1', x(t)); cursor.setAttribute('x2', x(t));
        dot.setAttribute('cx', x(t)); dot.setAttribute('cy', y(stepAt(zone.occupancy, t)));
      });
    });
    for (const t of timeTicks(start, end, width - left - right)) {
      root.append(svg('text', { x: x(t), y: height - 4, 'text-anchor': 'middle' }, clock(t, 0)));
    }
    const hover = svg('line', { class: 'axis', y1: 0, y2: height - 20, visibility: 'hidden' });
    const target = svg('rect', { x: left, y: 0, width: Math.max(1, width - left - right), height, fill: 'transparent', style: 'cursor:pointer' });
    const at = (event) => {
      const area = target.getBoundingClientRect();
      return start + Math.min(1, Math.max(0, (event.clientX - area.left) / area.width)) * (end - start);
    };
    target.addEventListener('pointermove', (event) => {
      const t = at(event);
      hover.setAttribute('x1', x(t)); hover.setAttribute('x2', x(t)); hover.setAttribute('visibility', 'visible');
      showTip(event, [clock(t), ...results.zones.map((z) => `${z.name}: ${stepAt(z.occupancy, t)}`)].join('\n'));
    });
    target.addEventListener('pointerleave', () => { hover.setAttribute('visibility', 'hidden'); hideTip(); });
    target.addEventListener('click', (event) => onSeek(at(event)));
    root.append(hover, target);
    queueMicrotask(() => box.update?.());
    return root;
  });
  box.setCursor = (t) => cursors.forEach((move) => move(t));
  return box;
}

/** Every visit as a dot, so small samples are not hidden behind bars. */
export function dwellStrips(results, onSeek) {
  const longest = Math.max(1, ...results.visits.map((v) => v.duration));
  return responsive((width) => {
    const left = 4;
    const right = 14;
    const rowHeight = 58;
    const height = results.zones.length * rowHeight + 24;
    const x = (s) => left + 6 + (s / longest) * (width - left - right - 6);
    const root = svg('svg', { class: 'chart', width, height, role: 'group', 'aria-label': 'Length of every visit by zone' });
    for (const t of timeTicks(0, longest, width, 60)) {
      root.append(svg('line', { class: 'grid', x1: x(t), x2: x(t), y1: 20, y2: height - 20 }),
        svg('text', { x: x(t), y: height - 5, 'text-anchor': 'middle' }, `${t} s`));
    }
    results.zones.forEach((zone, row) => {
      const visits = results.visits.filter((v) => v.zone === zone.id);
      const middle = row * rowHeight + 40;
      const { dwell } = zone.stats;
      root.append(svg('text', { class: 'title', x: left, y: row * rowHeight + 14 }, zone.name),
        svg('line', { class: 'axis', x1: left, x2: width - right, y1: middle, y2: middle }));
      for (const [value, name] of [[dwell.median_s, 'Median'], [dwell.p90_s, '90th percentile']]) {
        if (value === null) continue;
        root.append(tipped(svg('rect', { x: x(value) - 1.5, y: middle - 14, width: 3, height: 28, fill: 'var(--ink)' }),
          `${zone.name}\n${name} of ${plural(dwell.completed, 'completed visit')}: ${secs(value)}`));
      }
      // Dots that would overlap move to another lane.
      const lanes = [0, -11, 11, -5.5, 5.5].map((offset) => ({ offset, last: -Infinity }));
      [...visits].sort((a, b) => a.duration - b.duration).forEach((v) => {
        const lane = lanes.find((l) => x(v.duration) - l.last > 11) || lanes[0];
        lane.last = x(v.duration);
        root.append(tipped(svg('circle', {
        cx: x(v.duration), cy: middle + lane.offset, r: 5, fill: v.completed ? zoneColor(zone) : '#fff', 'fill-opacity': v.completed ? 0.75 : 1,
        stroke: v.completed ? '#fff' : zoneColor(zone), 'stroke-width': v.completed ? 1.5 : 2, style: 'cursor:pointer',
        onclick: () => onSeek(v.start),
      }), `Track ${v.track}, ${v.completed ? 'completed' : 'incomplete'}: ${secs(v.duration)}\nFrom ${clock(v.start)} to ${clock(v.end)}\n${v.completed ? '' : `${results.reasons.start[v.start_reason]}. ${results.reasons.end[v.end_reason]}.`}`.trim()));
      });
    });
    return root;
  });
}

/** Entries above the axis, exits below, one bar per time bin. */
export function rateChart(results, zone, onSeek) {
  const { start, end } = results.time;
  const bin = results.rate_bin_s;
  const { entries, exits } = zone.rates;
  const top = Math.max(1, ...entries, ...exits);
  return responsive((width) => {
    const left = 26;
    const height = 190;
    const middle = 84;
    const scale = 68 / top;
    const slot = (width - left) / entries.length;
    const bar = Math.min(24, Math.max(3, slot - 3));
    const root = svg('svg', { class: 'chart', width, height, role: 'img', 'aria-label': `Entries and exits per ${bin} seconds for ${zone.name}` });
    for (const v of countTicks(top)) {
      for (const sign of v ? [1, -1] : [1]) {
        const y = middle - sign * v * scale;
        root.append(svg('line', { class: v ? 'grid' : 'axis', x1: left, x2: width, y1: y, y2: y }),
          svg('text', { x: left - 7, y: y + 4, 'text-anchor': 'end' }, String(v)));
      }
    }
    entries.forEach((count, i) => {
      const x = left + i * slot + (slot - bar) / 2;
      if (count) root.append(svg('path', { d: column(x, middle, bar, count * scale, -1), fill: 'var(--ink)' }));
      if (exits[i]) root.append(svg('path', { d: column(x, middle, bar, exits[i] * scale, 1), fill: 'var(--blue-soft)' }));
      const from = start + i * bin;
      root.append(tipped(svg('rect', { x: left + i * slot, y: 10, width: slot, height: 148, fill: 'transparent', style: 'cursor:pointer', onclick: () => onSeek(from) }),
        `${clock(from, 0)} to ${clock(Math.min(end, from + bin), 0)}\nEntries: ${count}\nExits: ${exits[i]}`));
    });
    for (const t of timeTicks(start, end, width - left)) {
      root.append(svg('text', { x: Math.min(width - 14, left + ((t - start) / bin) * slot), y: height - 8, 'text-anchor': 'middle' }, clock(t, 0)));
    }
    return root;
  });
}

function column(x, base, width, length, direction) {
  const r = Math.min(3, width / 2, length);
  const tip = base + direction * length;
  return `M${x},${base}V${tip - direction * r}Q${x},${tip} ${x + r},${tip}H${x + width - r}Q${x + width},${tip} ${x + width},${tip - direction * r}V${base}Z`;
}
