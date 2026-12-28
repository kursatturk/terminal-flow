import { $, api, download, el } from './util.js';
import { S, changed, on, results } from './state.js';
import { draw } from './stage.js';
import { setRangeMode } from './dock.js';
import * as video from './view-video.js';
import * as zones from './view-zones.js';
import * as heatmap from './view-heatmap.js';
import * as flow from './view-flow.js';
import * as method from './view-method.js';

const views = { video, zones, heatmap, flow, method };
const names = { video: 'Video Analysis', zones: 'Zone Analytics', heatmap: 'Heatmap', flow: 'Passenger Flow', method: 'Methodology' };
const view = $('#view');

export function notice(text, isError = false) {
  const box = $('#notice');
  box.hidden = !text;
  box.className = `notice${isError ? ' error' : ''}`;
  box.replaceChildren(el('span', {}, text), el('button', { type: 'button', class: 'btn small', onclick: () => notice('') }, 'Close'));
}

const current = () => (views[location.hash.slice(1)] ? location.hash.slice(1) : 'video');

async function render() {
  const key = current();
  const active = views[key];
  document.body.dataset.view = key;
  document.title = `${names[key]} | TerminalFlow`;
  document.querySelectorAll('.rail nav a').forEach((a) => {
    const target = a.hash.slice(1);
    if (target === key) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    if (!results() && ['zones', 'heatmap', 'flow'].includes(target)) a.setAttribute('aria-disabled', 'true'); else a.removeAttribute('aria-disabled');
    a.title = names[target];
  });
  const needsZones = ['zones', 'flow'].includes(key);
  const blocked = ['zones', 'heatmap', 'flow'].includes(key) && (!results() || (needsZones && !results().zones.length));
  $('#change-video').hidden = key !== 'video' || !S.video;
  $('#export-menu').hidden = !results() || key === 'method';
  $('#export-menu').open = false;
  setRangeMode(key === 'heatmap' && !blocked);
  if (blocked) {
    $('#page-title').textContent = names[key];
    $('#page-sub').textContent = '';
    view.replaceChildren(el('section', { class: 'panel empty-page' }, el('h2', {}, results() ? 'This analysis has no zones' : 'No analysis yet'),
      el('p', { class: 'muted' }, results() ? 'Draw a zone on the video and update the results.' : 'Open a video or a sample, then start the analysis.'),
      el('a', { class: 'btn primary', href: '#video' }, 'Go to Video Analysis')));
  } else {
    try { await active.render(view); } catch (error) { notice(error.message, true); }
    if (key !== current()) return;
    $('#page-title').textContent = active.title();
    $('#page-sub').textContent = active.subtitle();
  }
  if (S.stale && key !== 'video') notice('Zones or the alert rule changed after these results were computed. Use "Update results" on the Video Analysis page.');
  changed('view');
}

function exportMenu() {
  if (!results()) return;
  const base = `analyses/${S.analysis.id}/exports/`;
  const files = [['Occupancy history', 'CSV, one row per frame and zone', 'occupancy.csv'], ['Entry and exit events', 'CSV', 'events.csv'],
    ['Completed dwell times', 'CSV, both crossings seen', 'dwell.csv'], ['All visits', 'CSV, with incomplete visits and reasons', 'visits.csv'],
    ['Zone transitions', 'CSV', 'transitions.csv'], ['Analysis summary', 'JSON', 'summary.json'], ['Heatmap', 'PNG, with scale and time range', null],
    ['Annotated video', 'Takes a few seconds to draw', 'annotated']];
  $('#export-list').replaceChildren(...files.map(([name, note, path]) => el('button', { type: 'button', onclick: async (event) => {
    const button = event.currentTarget;
    const small = button.querySelector('small');
    button.disabled = true;
    small.textContent = 'Preparing the file…';
    try { await download(path ? base + path : heatmap.exportPath()); } catch (error) { notice(error.message, true); }
    small.textContent = note;
    button.disabled = false;
  } }, name, el('small', {}, note))));
}

document.addEventListener('click', (event) => { if (!event.target.closest('#export-menu')) $('#export-menu').open = false; });
$('#change-video').addEventListener('click', () => { notice(''); video.chooseVideo(); });
addEventListener('hashchange', () => { if (!S.stale) notice(''); render(); scrollTo(0, 0); });
addEventListener('resize', () => changed('resize'));
on('refresh', render);
on('analysis', exportMenu);
on('time', draw);

async function start() {
  try {
    const [job, analyses] = await Promise.all([api('job'), api('analyses')]);
    if (job?.state === 'running') {
      S.job = job;
      S.video = (await api(`videos/${job.video_id}`));
    } else if (analyses.length) await video.restore(analyses[0]);
  } catch (error) { notice(error.message, true); }
  await render();
  if (S.job?.state === 'running') video.poll();
}
start();
