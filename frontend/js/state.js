import { api } from './util.js';

/** Shared application state. Views read it and call `changed` after they modify it. */
export const S = {
  video: null,        // the opened video
  zones: [],          // zones in the editor, normalised coordinates
  selected: null,     // id of the selected zone
  settings: null,     // detection settings for the next run
  rules: null,        // alert rules
  analysis: null,     // run record and results
  tracks: null,       // { times, tracks } for overlays
  frames: [],         // tracks by frame index
  time: 0,            // playhead, seconds of video time
  range: null,        // heatmap range [start, end]
  job: null,
  stale: false,       // zones or rules differ from the shown results
  highlight: null,    // track shown in the flow view
};

export const DEFAULTS = { confidence: 0.3, sample_fps: 8, max_seconds: 600, max_lost_s: 1.5, correct_motion: false, blur_people: false };
export const RULES = { threshold: 0.8, recovery: 0.5, min_duration_s: 3 };
S.settings = { ...DEFAULTS };
S.rules = { ...RULES };

const listeners = {};
export function on(topic, callback) { (listeners[topic] ||= []).push(callback); }
export function changed(topic) { for (const callback of listeners[topic] || []) callback(); }

export const results = () => S.analysis?.results;
export const zoneById = (id) => results()?.zones.find((z) => z.id === id);

/** True when the results on screen belong to the video in the editor. */
export const showsAnalysis = () => Boolean(S.analysis && S.video && S.analysis.video_id === S.video.id);

export function frameAt(time) {
  const times = S.tracks?.times || [];
  let low = 0;
  let high = times.length - 1;
  while (low < high) {
    const middle = (low + high + 1) >> 1;
    if (times[middle] <= time + 1e-4) low = middle; else high = middle - 1;
  }
  return low;
}

export function setTime(time) {
  const span = results()?.time;
  if (!span) return;
  S.time = Math.min(span.end, Math.max(span.start, time));
  changed('time');
}

export async function loadAnalysis(id) {
  const [analysis, tracks] = await Promise.all([api(`analyses/${id}`), api(`analyses/${id}/tracks`)]);
  S.tracks = tracks;
  S.frames = tracks.times.map(() => []);
  for (const track of tracks.tracks) {
    track.rows.forEach((row, index) => S.frames[row[0]].push({ track, index }));
  }
  S.time = 0;
  S.range = [analysis.results.time.start, analysis.results.time.end];
  S.highlight = null;
  adopt(analysis);
}

/** Use an analysis as the current one, including the zones and rules it was computed with. */
export function adopt(analysis) {
  S.analysis = analysis;
  S.zones = analysis.results.zones.map(({ id, name, capacity, color, points }) => ({ id, name, capacity, color, points }));
  S.rules = { ...analysis.results.rules };
  S.settings = { ...analysis.run.settings };
  S.stale = false;
  if (!S.zones.some((z) => z.id === S.selected)) S.selected = null;
  changed('analysis');
}
