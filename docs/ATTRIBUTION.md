# Attribution

The model, the videos and the evaluation labels are not in this repository. `scripts/fetch_assets.py` downloads them from the sources below and checks each file against a pinned SHA-256 checksum.

## Detection model

| | |
|---|---|
| Model | YOLOv10n, pretrained on COCO, used without changes |
| Source | https://huggingface.co/onnx-community/yolov10n, revision `57657320425ee34056408a57ad9d29c4d4815bd8` |
| File | `onnx/model.onnx`, FP32, 9,386,116 bytes |
| SHA-256 | `a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b` |
| Input | `images`, float32 [1, 3, 640, 640], RGB, 0 to 1, letterboxed |
| Output | `output0`, float32 [1, 300, 6], rows of x1, y1, x2, y2, score, class |
| Original work | Wang et al., "YOLOv10: Real-Time End-to-End Object Detection", 2024, https://github.com/THU-MIG/yolov10 |
| Licence | AGPL-3.0 |

AGPL-3.0 has conditions for distributing the model and for offering it over a network. Check them before you use this project beyond local evaluation.

## Sample videos

| Local file | Recording | Author | Licence |
|---|---|---|---|
| `cdg_terminal_2f.webm` | Paris Charles de Gaulle Airport, Terminal 2F, 7 May 2015. [Original](https://commons.wikimedia.org/wiki/File:Aeropuerto_Charles_de_Gaulle_-_Terminal_2F.webm) | ProtoplasmaKid, Wikimedia Commons | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) |
| `caviar_corridor_a.mpg` | Shopping centre in Lisbon, 20 January 2004. Sequence `OneStopMoveEnter1cor`. [Data page](https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/) | EC funded CAVIAR project, IST 2001 37540 | CC BY-SA, as stated on the data page |
| `caviar_corridor_b.mpg` | Same place and camera. Sequence `ThreePastShop1cor`. | EC funded CAVIAR project, IST 2001 37540 | CC BY-SA, as stated on the data page |

The CAVIAR data comes from the EC Funded CAVIAR project/IST 2001 37540, found at http://homepages.inf.ed.ac.uk/rbf/CAVIAR/. It is **not** airport footage. Its scenarios were acted by project members among other visitors. The hand-made labels (`cosme1gt.xml`, `c3ps1gt.xml`) come from the same page.

| File | SHA-256 |
|---|---|
| `cdg_terminal_2f.webm` | `930bc2e303d9940143520119607e7a2d9120bf7a22c6daebed385370f2bc0628` |
| `caviar_corridor_a.mpg` | `c9743f99f30002d7817fdfc10b599ef4b8ccb738477a00bae8e98175a98157ef` |
| `caviar_corridor_b.mpg` | `8a2aabaaf1b10234a1ab806006d37f78784c688bff809f661b7f0c617de02a88` |
| `caviar_corridor_a.xml` | `7c897c9c15d48f82b348d60c83220b988c4ba63e85b446c42a47418e07d4eb21` |
| `caviar_corridor_b.xml` | `0c1e26e11ec5023eb9e1472b97a93b854765fe5085b1dd16f4481aa78d8d532d` |

### Footage that was examined and rejected

[Hong Kong International Airport passenger hault area.webm](https://commons.wikimedia.org/wiki/File:Hong_Kong_International_Airport_passenger_hault_area.webm) was filmed from a moving luggage trolley and has several cuts. Fixed zones have no meaning in it.

## Screenshots

All screenshots in `docs/` show the recording "Aeropuerto Charles de Gaulle - Terminal 2F" by ProtoplasmaKid, Wikimedia Commons, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Changes: frames were aligned and scaled, people and the background crowd were blurred, a median background was computed, and zones, boxes, paths, heatmap and charts were added. The screenshots are shared under CC BY-SA 4.0. This does not extend to the source code.

## Methods

- ByteTrack: Zhang et al., "ByteTrack: Multi-Object Tracking by Associating Every Detection Box", ECCV 2022. The association order was reimplemented. No code was copied.
- Enlarged boxes for lost tracks: Yang et al., "Hard to Track Objects with Irregular Motions and Similar Appearances? Make It Easier by Buffering the Matching Space", WACV 2023.
- Kaplan and Meier, "Nonparametric Estimation from Incomplete Observations", 1958.

## Typeface

B612 by The B612 Project Authors, SIL Open Font License 1.1. The licence text is in `frontend/fonts/OFL.txt`. Airbus commissioned the typeface for cockpit displays.
