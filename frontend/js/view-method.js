import { el } from './util.js';
import { S, results } from './state.js';

export const title = () => 'Methodology';
export const subtitle = () => 'How the numbers are made, how well they match hand-labelled footage, and where they fail.';

const p = (...text) => el('p', {}, ...text);
const list = (...items) => el('ul', {}, items.map((i) => el('li', {}, i)));
const link = (text, href) => el('a', { href, target: '_blank', rel: 'noopener' }, text);
const table = (head, rows) => el('div', { class: 'table-wrap' }, el('table', {}, el('thead', {}, el('tr', {}, head.map((h, i) => el('th', { class: i && 'num', scope: 'col' }, h)))),
  el('tbody', {}, rows.map((r) => el('tr', {}, r.map((c, i) => el('td', { class: i && 'num' }, c)))))));

export async function render(container) {
  const [a, b] = await Promise.all(['a', 'b'].map((c) => fetch(`data/evaluation_${c}.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null)));
  const sections = [
    ['Detection model', p('People are found with ', link('YOLOv10n', 'https://huggingface.co/onnx-community/yolov10n'), ' running on the processor through ONNX Runtime. The model is pretrained on the public COCO dataset and used without changes. It was not trained on airport footage.'),
      p('Each analysed frame is scaled to fit 640 × 640 pixels without distortion. Boxes are converted back to video pixels. Only the COCO class "person" is used.')],
    ['Tracking', p('Boxes are linked over time with a method inspired by ByteTrack. A Kalman filter predicts where each person will be, using the real time between frames. Confident detections are matched first. Weak detections can continue a track but never start one.'),
      list('A track counts after three detections in a row.', 'A hidden person is remembered for 1.5 s by default.', 'Track numbers restart with every video. The same person can receive a second number after a long occlusion, so tracks are not unique people.')],
    ['Zones', p('A person is placed at the bottom centre of the box, which is roughly where the feet touch the floor. Zone outlines are stored as shares of the picture, so they do not depend on the display size.'),
      list('A change of side must last 0.4 s, and the average distance from the outline must exceed 4 % of the person\'s height. This stops jitter at the outline from creating events.', 'The entry or exit time is the moment the outline was crossed, interpolated between frames.', 'A zone side drawn along the edge of the picture stays open, because that edge is not a line people cross. Someone cut off by the bottom of the picture still counts.', 'In overlapping zones a person counts in each zone. The total under every page counts each person once.')],
    ['Occupancy and dwell time', p('Every frame stands for the time until the next one. Averages use these durations as weights, so uneven sampling does not distort them. Gaps longer than about one second are treated as not observed.'),
      p('A visit is completed when both crossings were seen. Visits already under way at the start, still open at the end, or cut off by a lost track are incomplete. They are listed separately, and a lost track never counts as an exit. Because long visits are more often incomplete, completed dwell times lean towards short stays. The Kaplan-Meier median corrects for visits without a seen exit.')],
    ['Heatmap', p('Every tracked detection adds the time of its frame to the cell under its ground point. The grid is then smoothed with a Gaussian that keeps the total unchanged. The result is in person-seconds per 1 % of the picture area, and does not change with the number of frames analysed per second.'),
      p('The background is a temporal median of the video, which removes most moving people.')],
    ['Movement between zones', p('A move counts when one track is seen leaving a zone and entering another within 10 s. If the track was not detected for more than one second during the move, it is listed as not confirmed and left out of the matrix. Separate tracks are never joined into one journey.')],
    ['Occupancy alerts', p('An alert starts when a zone stays at or above its alert level for the minimum duration. It ends when the count falls to the recovery level. Both levels are shares of a capacity that you enter. They are experimental indicators and not the real limits of a place. TerminalFlow does not report waiting times, because joining a queue and being served cannot be recognised from positions alone.')],
    ['Camera drift', p('Frames can be aligned with the first frame by matching image features outside the detected people. This corrects small shifts and rotations of a handheld camera. Without correction, the camera is still checked every two seconds and a warning appears when it moves by more than 2 % of the picture width.')],
    ['Privacy', list('There is no face recognition, no biometric identification and no estimate of age, gender or other traits.', 'People are not matched between cameras or videos, and no profiles are stored.', 'The server accepts connections from this computer only, and no data is sent elsewhere.', 'The optional blur covers whole people in the stored preview and exported video. People the detector misses are not blurred, so check a video before you share it.', 'Only the newest three uploads and six analyses are kept in the data folder.')],
    ['Measured performance', ...performance()],
    ['Measured accuracy', ...accuracy(a, b)],
    ['Known limitations', list('People who are far away, tightly grouped or partly hidden are often missed. Counts in dense crowds are far too low. In the airport sample the queue at the back is mostly missed, so it has no prepared zone.', 'When the feet are hidden, the ground point moves up and can fall into the wrong zone.', 'Reflections, posters and mannequins can be detected as people.', 'Nothing is measured in metres. That would need a calibrated camera.', 'A panning, zooming or travelling camera cannot be analysed.', 'Tracked people can be passengers, staff or visitors. The system cannot tell them apart.')],
  ];
  const id = (name) => `m-${name.toLowerCase().replace(/\W+/g, '-')}`;
  container.replaceChildren(el('div', { class: 'doc' },
    el('nav', { 'aria-label': 'Sections' }, sections.map(([name]) => el('a', { href: `#${id(name)}`, onclick: (e) => { e.preventDefault(); document.getElementById(id(name)).scrollIntoView({ block: 'start' }); } }, name))),
    el('div', { class: 'panel' }, sections.map(([name, ...content]) => el('section', { id: id(name) }, el('h2', {}, name), content)))));
}

function performance() {
  if (!results()) return [p('Run an analysis to see the speed on this computer.')];
  const { performance: m } = S.analysis.run;
  return [p(`Values from the analysis on screen: ${S.analysis.title}, processed on this computer without a graphics card.`),
    table(['Measure', 'Value'], [['Frames analysed', m.frames.toLocaleString('en')], ['Processing time', `${m.wall_s.toFixed(1)} s for ${m.video_s.toFixed(1)} s of video`], ['Speed', `${m.frames_per_s.toFixed(1)} frames per second`],
      ['Model inference, median', `${m.inference_ms_median.toFixed(0)} ms`], ['Model inference, 95th percentile', `${m.inference_ms_p95.toFixed(0)} ms`],
      ...Object.entries({ decode: 'Decoding', inference: 'Detection, mean', motion: 'Camera drift', tracking: 'Tracking', preview: 'Preview video' }).map(([k, name]) => [`${name} per frame`, `${m.stage_ms[k].toFixed(1)} ms`])])];
}

function accuracy(a, b) {
  if (!a || !b) return [p('No evaluation has been run on this installation.')];
  const share = (v) => `${(v * 100).toFixed(1)} %`;
  const row = (name, f) => [name, f(a), f(b)];
  const t = (r) => r.tracking['iou_0.5'];
  const error = (r) => { const z = Object.values(r.zones); return (z.reduce((s, x) => s + x.mean_abs_error, 0) / z.length).toFixed(2); };
  const total = (r, key, i) => Object.values(r.zones).reduce((s, z) => s + z[key][i], 0);
  return [p('Compared with the hand-labelled boxes of the ', link('CAVIAR project', 'https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/'), `, recorded in a Lisbon shopping centre. Settings were chosen on corridor A only. Corridor B is a second check. It was measured once before the last threshold change, which was chosen on corridor A. Both clips are about a minute long and share one camera, so these values say little about other places. There is no labelled airport footage, so accuracy in airports is not known.`),
    table(['Measure', 'Corridor A', 'Corridor B'], [row('Labelled people / tracks', (r) => `${r.labelled_people} / ${r.tracks}`), row('Precision', (r) => share(t(r).precision)), row('Recall', (r) => share(t(r).recall)), row('MOTA', (r) => share(t(r).MOTA)), row('IDF1', (r) => share(t(r).IDF1)), row('Track number changes', (r) => String(t(r).id_switches)),
      row('Mean occupancy error per zone', (r) => `${error(r)} people`), row('Entries, labelled / measured', (r) => `${total(r, 'entries', 0)} / ${total(r, 'entries', 1)}`), row('Exits, labelled / measured', (r) => `${total(r, 'exits', 0)} / ${total(r, 'exits', 1)}`), row('Moves, labelled / measured', (r) => r.transitions.join(' / '))]),
    p(el('span', { class: 'muted small' }, 'Boxes match at an intersection over union of 0.5. Zone values compare the same analytics on labelled and on detected boxes.'))];
}
