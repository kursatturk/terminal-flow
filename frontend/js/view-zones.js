import { clock, el, icon, percent, plural, secs, stepAt, zoneName } from './util.js';
import { S, on, results, zoneById } from './state.js';
import { mount } from './stage.js';
import { dwellStrips, occupancyStrips } from './charts.js';
import { goTo } from './dock.js';

let live = [];
let strips = null;

export const title = () => 'Zone Analytics';
export function subtitle() {
  const { time, tracks, zones } = results();
  return `${S.analysis.title}. ${secs(time.observed_s)} observed, ${plural(tracks, 'track')}, ${plural(zones.length, 'zone')}. Counts are temporary track numbers, not unique people.`;
}

export function render(container) {
  const data = results();
  live = [];
  const wrap = el('div', { class: 'stage-wrap' });
  strips = occupancyStrips(data, goTo);
  strips.update = () => strips.setCursor(S.time);
  container.replaceChildren(el('div', { class: 'stack' },
    el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Occupancy by zone'), el('span', { class: 'muted small' }, 'Average is weighted by video time')), comparison(data)),
    el('div', { class: 'cols wide-left' },
      el('div', { class: 'stack' }, el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Occupancy over time'),
        el('div', { class: 'legend' }, el('span', {}, el('i', { class: 'swatch', style: 'background:var(--amber);opacity:.35' }), 'Alert'), el('span', {}, el('i', { class: 'swatch', style: 'background:var(--red);opacity:.35' }), 'Alert above capacity'))),
      el('div', { class: 'body' }, strips)),
      el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Dwell time'),
        el('div', { class: 'legend' }, el('span', {}, 'Filled: completed visit'), el('span', {}, 'Hollow: incomplete visit'), el('span', {}, 'Bars: median, 90th percentile'))),
      el('div', { class: 'body' }, dwellStrips(data, goTo))),
      el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Incomplete visits')), censored(data))),
      el('div', { class: 'stack' },
        el('section', { class: 'panel', 'aria-label': 'Video at the selected time' }, wrap, el('div', { class: 'stage-bar muted small', style: 'min-height:38px' }, 'Click a chart, a table row or the timeline to move the video.')),
        el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Occupancy alerts')), alerts(data))))));
  mount(wrap, { maxHeight: '38vh' });
  tick();
}

function comparison(data) {
  const cell = (text, extra) => el('td', { class: 'num' }, text, extra && el('div', { class: 'muted small' }, extra));
  const head = [['Zone'], ['At playhead', 1], ['Average', 1], ['Peak', 1], ['Entries', 1], ['Exits', 1], ['Median dwell', 1], ['90th pct. dwell', 1], ['At or above alert level', 1]];
  return el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, el('tr', {}, head.map(([text, number]) => el('th', { class: number && 'num', scope: 'col' }, text)))),
    el('tbody', {}, data.zones.map((zone) => {
      const { stats } = zone;
      const now = el('td', { class: 'num big' });
      live.push(() => { now.textContent = String(stepAt(zone.occupancy, S.time)); });
      return el('tr', {}, el('td', {}, el('strong', {}, zoneName(zone)), el('div', { class: 'muted small' }, `Capacity ${zone.capacity}, alert at ${stats.alert_level}`)), now,
        cell(stats.average.toFixed(2)),
        cell(el('button', { type: 'button', class: 'cell-link', title: 'Go to the peak', onclick: () => stats.peak_time !== null && goTo(stats.peak_time) }, String(stats.peak)), stats.peak_time === null ? null : `at ${clock(stats.peak_time)}`),
        cell(String(stats.entries)), cell(String(stats.exits)),
        cell(secs(stats.dwell.median_s), plural(stats.dwell.completed, 'completed visit')), cell(secs(stats.dwell.p90_s)),
        cell(secs(stats.above_threshold_s), percent(stats.above_threshold_share)));
    }))));
}

function alerts(data) {
  if (!data.congestion.length) return el('p', { class: 'empty' }, `No zone stayed at its alert level for ${data.rules.min_duration_s} s.`);
  return el('div', {}, el('div', { class: 'scroll' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'Zone'), el('th', { scope: 'col', class: 'num' }, 'Start'), el('th', { scope: 'col', class: 'num' }, 'End'), el('th', { scope: 'col', class: 'num' }, 'Duration'), el('th', { scope: 'col', class: 'num' }, 'Peak'))),
    el('tbody', {}, data.congestion.map((c) => {
      const zone = zoneById(c.zone);
      const over = c.peak > zone.capacity;
      return el('tr', { class: 'go', onclick: () => goTo(c.start) },
        el('td', {}, el('button', { type: 'button', class: 'cell-link' }, zoneName(zone)), el('div', { class: `state small ${over ? 'crit' : 'warn'}` }, icon('alert'), over ? 'Above capacity' : 'Alert level')),
        el('td', { class: 'num' }, clock(c.start)), el('td', { class: 'num' }, c.recovered ? clock(c.end) : 'Open at end'), el('td', { class: 'num' }, secs(c.duration)), el('td', { class: 'num' }, String(c.peak)));
    })))), el('p', { class: 'body muted small' }, 'Experimental indicator based on the levels you set. It does not measure waiting time.'));
}

function censored(data) {
  const reasons = [['video_start', 'Inside when the video began', 'start_reason'], ['appeared', 'First detected inside', 'start_reason'], ['video_end', 'Inside when the video ended', 'end_reason'], ['left_view', 'Last seen at the picture edge', 'end_reason'], ['lost', 'Track lost inside', 'end_reason']];
  return el('div', {}, el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'Reason'), data.zones.map((z) => el('th', { class: 'num', scope: 'col' }, z.name)))),
    el('tbody', {}, reasons.map(([key, text, field]) => el('tr', {}, el('td', {}, text), data.zones.map((z) => el('td', { class: 'num' }, String(data.visits.filter((v) => v.zone === z.id && v[field] === key).length))))),
      el('tr', {}, el('td', {}, 'Median including incomplete visits'), data.zones.map((z) => el('td', { class: 'num' }, secs(z.stats.dwell.censoring_adjusted_median_s))))))),
  el('p', { class: 'body muted small' }, 'These visits are not in the completed dwell times and never count as an entry or exit that was not seen. The last row is a Kaplan-Meier estimate. A dash means that too few exits were seen.'));
}

function tick() { for (const f of live) f(); strips?.setCursor(S.time); }
on('time', () => { if (document.body.dataset.view === 'zones') tick(); });
