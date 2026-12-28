# TerminalFlow

[![Tests](https://github.com/kursatturk/terminal-flow/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/kursatturk/terminal-flow/actions/workflows/tests.yml)

Computer vision for airport passenger flow analysis. TerminalFlow detects and tracks people in recorded video, measures occupancy and dwell time in zones that you draw, and shows how people move between them. It runs locally on an ordinary CPU.

![Video Analysis page with three zones on an airport concourse](docs/video-analysis.png)

This is a research and portfolio prototype, not a certified or operational airport system.

**What is pretrained and what is custom.** The person detector is a pretrained [YOLOv10n](https://github.com/THU-MIG/yolov10) model, used without changes or fine-tuning. The tracking, camera drift correction, zone analytics, dwell time estimation, heatmaps, flow analysis and interface were written for this project. The tracker follows the published ByteTrack association order.

## Features

### Video analysis and interactive zones

Open a sample or upload a recording. Draw polygon zones, move their vertices, set capacities, and save or load them as JSON. Zones and alert rules can change after processing, because results are computed from stored tracks.

### Occupancy, dwell time and congestion

Time-weighted occupancy, peaks, entries, exits and dwell times per zone. Visits whose start or end was not seen are listed separately. An experimental congestion alert starts when a zone stays at a set share of the capacity you entered, and ends at a lower recovery level.

![Zone Analytics page with occupancy charts and alerts](docs/zone-analytics.png)

### Heatmaps and movement

Person-seconds in the picture, with time range, smoothing, opacity and a comparison view. Passenger Flow shows trajectories, moves between zones, a transition matrix and net direction.

| Heatmap | Trajectories |
|---|---|
| ![Heatmap page](docs/heatmap.png) | ![Trajectories on the Passenger Flow page](docs/trajectories.png) |

![Passenger Flow page with moves between zones](docs/passenger-flow.png)

Results can be exported as CSV, JSON, a PNG heatmap and an annotated video.

*Screenshots: adapted from video by ProtoplasmaKid, Wikimedia Commons, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). People and the background crowd are blurred. See [attribution](docs/ATTRIBUTION.md#screenshots).*

## Installation

You need Windows 10 or 11, [Python 3.12](https://www.python.org/downloads/), [Git](https://git-scm.com/) and about 500 MB of disk space. In Command Prompt:

```bat
git clone https://github.com/kursatturk/terminal-flow.git
cd terminal-flow
start.cmd
```

The first start creates `.venv`, installs pinned packages, and downloads the model and sample videos (36 MB) with SHA-256 checks. The browser then opens at http://127.0.0.1:8002. Press Ctrl+C to stop.

To use another port, run `set TERMINALFLOW_PORT=8010` before `start.cmd`. FFmpeg on the `PATH` is optional and gives H.264 previews. Without it, OpenCV writes VP8.

## Architecture

```mermaid
flowchart TB
    subgraph P["Video processing, runs once per video"]
        direction LR
        V[Recorded<br/>video] --> S[Frame<br/>sampling]
        S --> D[Pretrained<br/>YOLOv10n]
        D --> R[Camera drift<br/>correction]
        R --> T[Kalman<br/>tracking]
    end
    subgraph A["Spatial analytics, updated when zones change"]
        direction LR
        Z[Zones and<br/>alert rules] --> O[Occupancy<br/>and alerts]
        Z --> W[Dwell<br/>time]
        Z --> M[Zone<br/>transitions]
        H[Heatmap and<br/>trajectories]
    end
    P -->|stored tracks| A
    A --> U[FastAPI on localhost:<br/>browser interface and exports]
```

Video processing is slow and runs once. Tracks are written to disk frame by frame, so memory use does not grow with video length. The analytics read only the tracks and update at once.

`app/` holds the pipeline and API, `frontend/` the interface in plain JavaScript, `zones/` the prepared zones, `scripts/` the downloads and evaluation, and `tests/` the tests.

## Methodology

- **Detection.** YOLOv10n, pretrained on COCO. Only the class "person" is kept. The model was not trained on airport footage.
- **Tracking.** A constant-velocity Kalman filter uses the real time between frames. Confident detections are matched first. Weak ones can continue a track but never start one. Tracks are confirmed after three detections and kept for 1.5 s while hidden.
- **Position.** The bottom centre of the box approximates where a person stands.
- **Entries and exits.** A change of side must last 0.4 s, with an average distance from the outline above 4 % of the person's height. The event time is interpolated to the crossing.
- **Dwell time.** A visit is complete when both its entry and exit were seen. Counting only complete visits favours short stays, so a **Kaplan-Meier** median is also reported. It treats visits with a seen entry but no seen exit as right-censored. A lost track never counts as an exit.
- **Heatmap.** Each detection adds the duration of its frame to one grid cell. Gaussian smoothing keeps the total.
- **Transitions.** The same track must be seen leaving one zone and entering another within 10 s. Separate tracks are never joined.
- **Camera drift.** Small shifts and rotations are corrected against the first frame.

## Evaluation

### Labelled footage from a shopping centre

All accuracy figures come from hand-labelled [CAVIAR](https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/) footage of a **Lisbon shopping centre corridor, not an airport**. The same zone analytics ran on the labels and on the tracker output, at 8.3 frames per second. Boxes match at an IoU of 0.5.

| | Corridor A, used to choose settings | Corridor B, secondary clip |
|---|---:|---:|
| Labelled people / tracks | 19 / 19 | 14 / 19 |
| Precision | 99.9 % | 96.3 % |
| Recall | 84.6 % | 76.3 % |
| MOTA | 84.3 % | 73.1 % |
| IDF1 | 85.4 % | 76.8 % |
| Identity switches | 11 | 7 |
| Mean occupancy error per zone | 0.20 people | 0.18 people |
| Entries, labelled / measured | 48 / 54 | 23 / 23 |
| Exits, labelled / measured | 51 / 55 | 20 / 19 |
| Moves between zones, labelled / measured | 42 / 47 | 16 / 18 |

Corridor B is a secondary check, not a fully untouched test set. It was evaluated once before the final change of the confidence threshold, from 0.35 to 0.30. That change was chosen on corridor A, and recall on B moved from 75.5 % to 76.3 %.

Both clips last about a minute and come from the same camera, so the figures say little about other places. Dwell time is less reliable than occupancy, because a lost track splits a visit. In the far zone of corridor A, the median of complete visits was 2.9 s, against 15.7 s from the labels.

### Airport clip

The airport clip has no labels, so **accuracy in airports is not known**. As a plausibility check, people in six frames were counted by eye before the system's counts were read. The totals were 54 by eye and 58 by the system in three zones, with mean differences of 0.3 to 1.0 people per zone and frame. The dense queue at the back was mostly missed, so the sample has no zone there.

## CPU performance

Measured in the application on an AMD Ryzen 3 1300X with 8 GB RAM and Windows 10, at 8 analysed frames per second of video, with other programs running.

| Video | Length | Processing time | Speed | Median inference |
|---|---:|---:|---:|---:|
| Airport, 1080p, drift correction and blur | 23 s | 45 s | 4.1 frames/s | 124 ms |
| Corridor A, 384 × 288 | 64 s | 72 s | 7.1 frames/s | 118 ms |

These runs were slower than real time. Background load matters: another run of the airport clip took 79 s.

## Testing

The tests need the environment that `start.cmd` creates.

```bat
.venv\Scripts\python -m pytest -m "not real"
.venv\Scripts\python -m pytest -m real
```

The first command runs the offline tests on synthetic data. [GitHub Actions](https://github.com/kursatturk/terminal-flow/actions/workflows/tests.yml) runs them on Windows and Ubuntu. The second runs the real model on short sections of the sample videos, and is run locally because it needs the downloads.

To repeat the accuracy evaluation:

```bat
.venv\Scripts\python scripts\fetch_assets.py --labels
.venv\Scripts\python scripts\evaluate.py a
.venv\Scripts\python scripts\evaluate.py b
```

## Limitations

- Dense crowds are strongly undercounted. Distant, grouped or partly hidden people are often missed.
- The same person can receive a new number, so tracks are not unique people.
- When the feet are hidden, the position moves up and can fall into the wrong zone.
- Nothing is measured in metres, and the heatmap is not a density per square metre.
- Panning, zooming or travelling cameras are not supported.
- Waiting time is not reported, because joining a queue and being served cannot be recognised from positions alone.
- Passengers, staff and visitors cannot be told apart.

## Privacy

- There is no face recognition, biometric identification or estimate of personal traits. People are not matched between videos.
- The server listens on `127.0.0.1` only. The internet is used only to download packages, the model and the samples.
- Blurring is optional and covers detected people only. Check a video before you share it.
- Uploads and results stay in the `data` folder, which keeps the three newest uploads and six newest analyses.

Recording people can be subject to data protection law. Make sure you are allowed to use a video before you analyse it.

## Licences and attribution

Sources, authors, checksums and changes are listed in [docs/ATTRIBUTION.md](docs/ATTRIBUTION.md).

- **YOLOv10n** is licensed under AGPL-3.0. It is downloaded during setup and is not part of this repository.
- **Airport video** by ProtoplasmaKid, Wikimedia Commons, CC BY-SA 4.0. Not part of this repository, but the screenshots are adapted from it and shared under the same licence.
- **Corridor videos and labels** come from the EC Funded CAVIAR project/IST 2001 37540, found at http://homepages.inf.ed.ac.uk/rbf/CAVIAR/, CC BY-SA. Not part of this repository.
- **B612** typeface, SIL Open Font License 1.1, included with its [licence](frontend/fonts/OFL.txt).

No licence has been chosen for the source code of this project yet.
