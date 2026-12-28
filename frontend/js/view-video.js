import { $, api, clock, download, el, icon, percent, plural, zoneColor } from './util.js';
import { DEFAULTS, RULES, S, adopt, changed, loadAnalysis, on, results, showsAnalysis } from './state.js';
import { MAX_ZONES, draw, edited, isDrawing, mount, recompute, refresh, setSpeed, show, startDrawing, stopDrawing } from './stage.js';
import { notice } from './main.js';

let root = null;
let choosing = false;
let hint = '';
let samples = [];
let recent = [];

export const title = () => (S.video && !choosing ? S.video.title : 'Video Analysis');
export function subtitle() {
  if (!S.video || choosing) return 'Choose a recorded video from a fixed camera, mark the zones and start the analysis.';
  const { width, height, fps, duration } = S.video.info;
  const facts = `${width} × ${height}, ${Math.round(fps)} fps${duration ? `, ${clock(duration, 0)} min` : ''}`;
  return S.video.sample ? `${S.video.sample.place} ${facts}. Source: ${S.video.sample.credit}.` : facts;
}

export async function render(container) {
  root = container;
  if (!S.video || choosing) {
    [samples, recent] = await Promise.all([api('samples'), api('analyses')]);
    root.replaceChildren(sourcePanel());
    return;
  }
  workspace();
}

export function chooseVideo() { choosing = true; changed('refresh'); }

// Source ------------------------------------------------------------------

function sourcePanel() {
  const input = el('input', { type: 'file', accept: '.mp4,.m4v,.mov,.avi,.mkv,.webm,.ogv,.mpg,.mpeg', hidden: true, onchange: () => upload(input.files[0]) });
  const zone = el('div', { class: 'drop' },
    el('p', {}, 'Drop a video here'),
    el('button', { type: 'button', class: 'btn primary', onclick: () => input.click() }, 'Choose a file'),
    el('p', { class: 'muted small' }, 'MP4, WebM, MOV, AVI, MKV or MPEG, up to 500 MB'), input);
  for (const type of ['dragenter', 'dragover']) zone.addEventListener(type, (e) => { e.preventDefault(); zone.classList.add('over'); });
  for (const type of ['dragleave', 'drop']) zone.addEventListener(type, (e) => { e.preventDefault(); zone.classList.remove('over'); });
  zone.addEventListener('drop', (e) => upload(e.dataTransfer.files[0]));
  const missing = samples.some((s) => !s.available);
  return el('div', { class: 'stack' },
    S.video && el('div', {}, el('button', { type: 'button', class: 'btn', onclick: () => { choosing = false; changed('refresh'); } }, `Back to ${S.video.title}`)),
    el('div', { class: 'panel source' },
      el('div', {}, el('h2', {}, 'Your video'), zone),
      el('div', {}, el('h2', {}, 'Sample recordings'),
        el('p', { class: 'muted' }, 'Zones and settings are already prepared.'),
        samples.map((s) => el('div', { class: 'sample' },
          el('h3', {}, s.title), el('p', { class: 'muted' }, `${s.place} ${s.about}`),
          el('button', { type: 'button', class: 'btn', disabled: !s.available, 'aria-label': `Open ${s.title}`, onclick: () => openSample(s.id) }, 'Open'))),
        missing && el('p', { class: 'muted' }, 'Some samples are not installed. Run scripts\\fetch_assets.py to download them.'))),
    recent.length > 0 && el('section', { class: 'panel' }, el('header', {}, el('h2', {}, 'Earlier analyses'), el('span', { class: 'muted small' }, 'The newest six are kept')),
      el('table', {}, el('tbody', {}, recent.map((a) => el('tr', {},
        el('td', {}, a.title), el('td', { class: 'muted' }, a.created),
        el('td', { class: 'num' }, el('button', { type: 'button', class: 'btn small', onclick: () => openAnalysis(a) }, 'Open'), ' ',
          el('button', { type: 'button', class: 'icon-btn', 'aria-label': `Delete the analysis of ${a.title} from ${a.created}`, onclick: () => remove(a) }, icon('trash')))))))));
}

function useVideo(video) {
  S.video = video;
  S.zones = video.zones || [];
  S.settings = { ...DEFAULTS, ...video.settings };
  S.rules = { ...RULES };
  S.selected = null;
  S.analysis = null;
  S.tracks = null;
  S.frames = [];
  S.stale = false;
  choosing = false;
  hint = '';
  changed('analysis');
  changed('refresh');
}

async function openSample(id) {
  try { useVideo(await api(`samples/${id}/open`, { method: 'POST' })); } catch (error) { notice(error.message, true); }
}

async function upload(file) {
  if (!file) return;
  notice(`Reading ${file.name}…`);
  const body = new FormData();
  body.append('file', file);
  try { useVideo(await api('videos', { method: 'POST', body })); notice(''); } catch (error) { notice(error.message, true); }
}

async function openAnalysis(item) {
  try { await restore(item); choosing = false; changed('refresh'); } catch (error) { notice(error.message, true); }
}

async function remove(item) {
  try { await api(`analyses/${item.id}`, { method: 'DELETE' }); } catch (error) { notice(error.message, true); }
  if (S.analysis?.id === item.id) { S.analysis = null; S.tracks = null; S.frames = []; changed('analysis'); }
  changed('refresh');
}

/** Show a stored analysis. Its uploaded source may be gone, the preview is still there. */
export async function restore(item) {
  await loadAnalysis(item.id);
  const { width, height, source_fps: fps, performance } = S.analysis.run;
  S.video = { id: item.video_id, title: item.title, sample: item.sample, info: { width, height, fps, duration: performance.video_s } };
}

// Workspace ---------------------------------------------------------------

function workspace() {
  const wrap = el('div', { class: 'stage-wrap' });
  root.replaceChildren(el('div', { class: 'cols video' },
    el('section', { class: 'panel', 'aria-label': 'Video' }, wrap, el('div', { class: 'stage-bar', id: 'stage-bar' })),
    el('section', { class: 'panel', id: 'inspector', 'aria-label': 'Zones and settings' })));
  mount(wrap, { editor: true, onMessage: (text) => { hint = text; bar(); }, maxHeight: showsAnalysis() ? '66vh' : '72vh' });
  bar();
  inspector();
}

function bar() {
  const box = $('#stage-bar');
  if (!box) return;
  const toggle = (key, text) => el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: show[key], onchange: (e) => { show[key] = e.target.checked; draw(); } }), text);
  const items = [];
  if (isDrawing()) {
    items.push(el('span', {}, 'Click to place vertices. Click the first vertex or press Enter to close the zone.'),
      el('button', { type: 'button', class: 'btn small push', onclick: () => { hint = ''; stopDrawing(); } }, 'Cancel zone'));
  } else if (showsAnalysis()) {
    items.push(toggle('boxes', 'People'), toggle('trails', 'Recent paths'),
      el('label', { class: 'check push' }, 'Speed', el('select', { style: 'width:auto', onchange: (e) => setSpeed(Number(e.target.value)) },
        [0.5, 1, 2, 4].map((v) => el('option', { value: String(v), selected: v === 1 }, `${v}×`)))));
  } else {
    items.push(el('span', { class: 'muted' }, S.zones.length ? 'Select a zone to move it or edit its vertices.' : 'Draw at least one zone to measure occupancy and movement.'));
  }
  if (hint) items.push(el('span', { class: 'state warn', role: 'status', style: 'white-space:normal' }, icon('alert'), hint));
  else if (S.selected && !isDrawing()) items.push(el('span', { class: 'muted small' }, 'Drag a small dot to add a vertex. Double-click a vertex to remove it.'));
  box.replaceChildren(...items);
}

const setting = (label, value, input) => el('label', { class: 'field' }, el('span', {}, label, el('output', {}, value)), input);

function slider(label, key, min, max, step, format, target = S.settings, after = () => {}) {
  const output = el('output', {}, format(target[key]));
  return el('label', { class: 'field' }, el('span', {}, label, output), el('input', { type: 'range', min: String(min), max: String(max), step: String(step), value: String(target[key]),
    oninput: (e) => { target[key] = Number(e.target.value); output.textContent = format(target[key]); after(); } }));
}

function inspector() {
  const box = $('#inspector');
  if (!box) return;
  const running = S.job?.state === 'running';
  const mine = running && S.job.video_id === S.video.id;
  const file = el('input', { type: 'file', accept: '.json,application/json', hidden: true, onchange: () => importZones(file) });
  const open = [...box.querySelectorAll('details[open]')].map((d) => d.dataset.key);
  const section = (key, name, ...content) => el('div', { class: 'group' }, el('details', { 'data-key': key, open: open.includes(key) }, el('summary', {}, name), el('div', { class: 'fields' }, content)));
  const ruleEdit = () => { if (showsAnalysis() && !S.stale) { S.stale = true; action(); draw(); } };

  box.replaceChildren(
    el('header', {}, el('h2', {}, 'Zones'), el('button', { type: 'button', class: 'btn small', disabled: isDrawing() || S.zones.length >= MAX_ZONES, onclick: startDrawing }, 'Draw zone')),
    el('div', {}, S.zones.length > 0 && el('div', { class: 'zone-head' }, el('span'), el('span', {}, 'Name'), el('span', {}, 'Capacity')), S.zones.map(zoneRow)),
    el('div', { class: 'body', style: 'display:grid;gap:10px' },
      !S.zones.length && el('p', { class: 'muted' }, 'No zones yet.'),
      S.zones.length > 1 && el('p', { class: 'muted small' }, 'Where zones overlap, a person counts in each of them. For movement between zones, the one higher in this list wins.'),
      el('div', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
        el('button', { type: 'button', class: 'btn small', onclick: () => file.click() }, 'Import'),
        el('button', { type: 'button', class: 'btn small', disabled: !S.zones.length, onclick: saveZones }, 'Save as JSON'),
        el('button', { type: 'button', class: 'btn small', disabled: !S.zones.length && !S.video.sample, onclick: resetZones }, 'Reset'), file)),
    section('alerts', 'Alert rule',
      slider('Alert at', 'threshold', 0.1, 1.5, 0.05, (v) => `${percent(v)} of capacity`, S.rules, () => { if (S.rules.recovery >= S.rules.threshold) S.rules.recovery = Math.max(0, S.rules.threshold - 0.05); ruleEdit(); }),
      slider('Recovered at', 'recovery', 0, 1.4, 0.05, (v) => `${percent(v)} of capacity`, S.rules, ruleEdit),
      setting('Minimum duration', 'seconds', el('input', { type: 'number', min: '0', max: '3600', step: '0.5', value: String(S.rules.min_duration_s), onchange: (e) => { S.rules.min_duration_s = Math.max(0, Number(e.target.value) || 0); ruleEdit(); } })),
      el('p', { class: 'muted small' }, 'Experimental. You define the capacity and levels, they do not describe the real limits of a place.')),
    section('detection', 'Detection',
      slider('Minimum confidence', 'confidence', 0.1, 0.9, 0.05, (v) => v.toFixed(2)),
      slider('Frames analysed per second', 'sample_fps', 1, 15, 1, (v) => String(v)),
      slider('Remember hidden people for', 'max_lost_s', 0.5, 5, 0.5, (v) => `${v.toFixed(1)} s`),
      setting('Stop after', 'minutes', el('input', { type: 'number', min: '1', max: '30', value: String(Math.round(S.settings.max_seconds / 60)), onchange: (e) => { S.settings.max_seconds = 60 * Math.min(30, Math.max(1, Number(e.target.value) || 10)); e.target.value = String(S.settings.max_seconds / 60); } })),
      checkbox('correct_motion', 'Correct small camera drift', 'For handheld or vibrating cameras. Panning cameras cannot be corrected.'),
      checkbox('blur_people', 'Blur people in the preview', 'Applies to playback and to the exported video. Missed people are not blurred.')),
    el('div', { class: 'group', id: 'action' }));
  action(mine);
}

function checkbox(key, label, help) {
  return el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: S.settings[key], onchange: (e) => { S.settings[key] = e.target.checked; } }),
    el('span', {}, label, el('br'), el('span', { class: 'muted small' }, help)));
}

function zoneRow(zone, index) {
  const fault = (input, text) => { hint = text; input.value = input.defaultValue; bar(); };
  return el('div', { class: `zone-row${zone.id === S.selected ? ' selected' : ''}`, onclick: (e) => { if (S.selected !== zone.id && !e.target.closest('button')) { S.selected = zone.id; draw(); markRows(); bar(); } }, 'data-id': zone.id },
    el('i', { class: 'swatch', style: `background:${zoneColor(zone)}` }),
    el('input', { type: 'text', maxlength: '40', value: zone.name, 'aria-label': `Name of zone ${index + 1}`, onchange: (e) => {
      const name = e.target.value.trim().replace(/\s+/g, ' ');
      if (!name) { fault(e.target, 'A zone needs a name.'); return; }
      if (S.zones.some((z) => z !== zone && z.name.toLowerCase() === name.toLowerCase())) { fault(e.target, `Another zone is already called "${name}".`); return; }
      zone.name = name; hint = ''; edited();
    } }),
    el('input', { type: 'number', min: '1', max: '10000', step: '1', value: String(zone.capacity), 'aria-label': `Capacity of ${zone.name}`, onchange: (e) => {
      const value = Number(e.target.value);
      if (!Number.isInteger(value) || value < 1 || value > 10000) { fault(e.target, 'Capacity must be a whole number from 1 to 10000.'); return; }
      zone.capacity = value; hint = ''; edited();
    } }),
    el('span', { class: 'tools' },
      el('button', { type: 'button', class: 'icon-btn', disabled: index === 0, 'aria-label': `Move ${zone.name} up`, title: 'Move up', onclick: () => {
        const order = [...S.zones];
        [order[index - 1], order[index]] = [order[index], order[index - 1]];
        S.zones = order; edited();
      } }, icon('up')),
      el('button', { type: 'button', class: 'icon-btn', 'aria-label': `Delete ${zone.name}`, title: 'Delete', onclick: () => {
        S.zones = S.zones.filter((z) => z !== zone);
        if (S.selected === zone.id) S.selected = null;
        edited();
      } }, icon('trash'))));
}

const markRows = () => root.querySelectorAll('.zone-row').forEach((r) => r.classList.toggle('selected', r.dataset.id === S.selected));

function action() {
  const box = $('#action');
  if (!box) return;
  const job = S.job;
  if (job?.state === 'running') {
    const left = job.remaining_s === null ? 'Estimating the remaining time' : `About ${clock(job.remaining_s, 0)} min left`;
    box.replaceChildren(el('strong', {}, job.video_id === S.video.id ? 'Analysing the video' : `Analysing ${job.title}`),
      el('div', { class: 'progress', role: 'progressbar', 'aria-label': 'Analysis progress', 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(job.progress * 100) }, el('i', { style: `width:${job.progress * 100}%` })),
      el('p', { class: 'muted' }, `${plural(job.frames, 'frame')}, ${plural(job.tracks, 'track')}. ${left}.`),
      el('button', { type: 'button', class: 'btn wide', onclick: cancel }, 'Cancel analysis'));
    return;
  }
  const start = (primary, text) => el('button', { type: 'button', class: `btn wide${primary ? ' primary' : ''}`, disabled: isDrawing(), onclick: begin }, text);
  if (!showsAnalysis()) {
    box.replaceChildren(start(true, 'Start analysis'));
  } else if (S.stale) {
    box.replaceChildren(el('p', {}, 'Zones or alert rule changed. The video does not need to be processed again.'),
      el('button', { type: 'button', class: 'btn primary wide', disabled: isDrawing(), onclick: update }, 'Update results'));
  } else {
    const { performance } = S.analysis.run;
    box.replaceChildren(el('p', { class: 'state', style: 'white-space:normal' }, icon('check'), `Analysed ${plural(performance.frames, 'frame')} in ${clock(performance.wall_s, 0)} min`),
      el('a', { class: 'btn primary wide', href: '#zones' }, 'Open zone analytics'), start(false, 'Process the video again'));
  }
}

async function begin() {
  try {
    S.job = await api('analyses', { json: { video_id: S.video.id, zones: S.zones, settings: S.settings, rules: S.rules } });
    notice('');
    action();
    poll();
  } catch (error) { notice(error.message, true); }
}

async function cancel(event) {
  event.target.disabled = true;
  try { await api('job/cancel', { method: 'POST' }); } catch (error) { notice(error.message, true); }
}

let polling = false;
/** Follow the running job until it ends. */
export async function poll() {
  if (polling) return;
  polling = true;
  let failures = 0;
  while (S.job?.state === 'running') {
    await new Promise((resolve) => { setTimeout(resolve, 500); });
    try { S.job = await api('job'); failures = 0; } catch (error) {
      failures += 1;
      if (failures === 6) { notice(error.message, true); break; }
      continue;
    }
    action();
  }
  polling = false;
  const job = S.job;
  if (!job || job.state === 'running') return;
  if (job.state === 'done') {
    const item = (await api('analyses')).find((a) => a.id === job.id);
    if (item && (!S.video || S.video.id === job.video_id)) {
      const sample = S.video;
      await restore(item);
      if (sample) S.video = sample;
      notice(S.analysis.run.warnings.join(' '));
      changed('refresh');
      return;
    }
  }
  if (job.state === 'failed') notice(`The analysis stopped. ${job.error}`, true);
  if (job.state === 'cancelled') notice('The analysis was cancelled. Nothing was saved.');
  changed('refresh');
}

async function update() {
  try { adopt(await recompute()); notice(''); } catch (error) { notice(error.message, true); }
}

async function saveZones() {
  const { width, height } = S.video.info;
  try { await download('zones/export', { json: { zones: S.zones, width, height, title: S.video.title } }); } catch (error) { hint = error.message; bar(); }
}

async function importZones(input) {
  try {
    const config = JSON.parse(await input.files[0].text());
    S.zones = await api('zones/import', { json: config });
    S.selected = null;
    hint = '';
    const { width, height } = config.video || {};
    if (width && Math.abs(width / height - S.video.info.width / S.video.info.height) > 0.02) hint = 'These zones were drawn on a video with another aspect ratio. Check their position.';
    edited();
  } catch (error) { hint = error instanceof SyntaxError ? 'This file is not valid JSON.' : error.message; bar(); }
}

/** Back to the prepared zones of a sample, or to an empty configuration. */
async function resetZones() {
  let original = [];
  try { if (S.video.sample) original = (await api(`samples/${S.video.sample.id}/open`, { method: 'POST' })).zones; } catch { /* the sample file is gone */ }
  S.zones = original;
  S.rules = { ...RULES };
  S.selected = null;
  hint = '';
  edited();
}

on('zones', () => { if (root?.isConnected && !choosing && S.video) { draw(); bar(); inspector(); } });
// The click that closes the outline would take the focus away again, so wait for it.
on('zone-added', () => setTimeout(() => {
  const input = root?.querySelector(`.zone-row[data-id="${S.selected}"] input[type=text]`);
  input?.focus();
  input?.select();
}));
on('analysis', () => { if (root?.isConnected && !choosing && S.video && $('#inspector')) { refresh(); bar(); inspector(); } });
