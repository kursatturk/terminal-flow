"""Download the detection model, the sample videos and the evaluation labels.

    python scripts/fetch_assets.py             model and sample videos (36 MB)
    python scripts/fetch_assets.py --model     model only (9 MB)
    python scripts/fetch_assets.py --labels    also the ground truth used by evaluate.py (26 MB)

Every file is pinned to a SHA-256 checksum and none is tracked in Git.
Sources, authors and licences are listed in docs/ATTRIBUTION.md.
"""
import argparse
import hashlib
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"
CAVIAR = "https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA2/"
HUGGING_FACE = "https://huggingface.co/onnx-community/yolov10n/resolve/57657320425ee34056408a57ad9d29c4d4815bd8/"

MODEL = [("models/yolov10n.onnx", HUGGING_FACE + "onnx/model.onnx",
          "a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b")]
SAMPLES = [
    ("samples/cdg_terminal_2f.webm", COMMONS + "9/9f/Aeropuerto_Charles_de_Gaulle_-_Terminal_2F.webm",
     "930bc2e303d9940143520119607e7a2d9120bf7a22c6daebed385370f2bc0628"),
    ("samples/caviar_corridor_a.mpg", CAVIAR + "OneStopMoveEnter1cor/OneStopMoveEnter1cor.mpg",
     "c9743f99f30002d7817fdfc10b599ef4b8ccb738477a00bae8e98175a98157ef"),
    ("samples/caviar_corridor_b.mpg", CAVIAR + "ThreePastShop1cor/ThreePastShop1cor.mpg",
     "8a2aabaaf1b10234a1ab806006d37f78784c688bff809f661b7f0c617de02a88"),
]
LABELS = [
    ("samples/caviar_corridor_a.xml", CAVIAR + "OneStopMoveEnter1cor/cosme1gt.xml",
     "7c897c9c15d48f82b348d60c83220b988c4ba63e85b446c42a47418e07d4eb21"),
    ("samples/caviar_corridor_b.xml", CAVIAR + "ThreePastShop1cor/c3ps1gt.xml",
     "0c1e26e11ec5023eb9e1472b97a93b854765fe5085b1dd16f4481aa78d8d532d"),
]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(name: str, url: str, expected: str) -> bool:
    path = ROOT / name
    if path.is_file() and sha256(path) == expected:
        print(f"  present     {name}")
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "TerminalFlow-setup/1.0"})
        with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as out:
            while chunk := response.read(1 << 20):
                out.write(chunk)
        if sha256(partial) != expected:
            raise ValueError("the checksum does not match, so the file was discarded")
        partial.replace(path)
    except (OSError, ValueError) as error:
        partial.unlink(missing_ok=True)
        print(f"  failed      {name}: {error}")
        return False
    print(f"  downloaded  {name}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", action="store_true", help="download only the model")
    parser.add_argument("--labels", action="store_true", help="also download the evaluation labels")
    args = parser.parse_args()
    model_ok = all([fetch(*item) for item in MODEL])
    if not args.model:
        extra_ok = all([fetch(*item) for item in SAMPLES + (LABELS if args.labels else [])])
        if not extra_ok:
            print("  Some sample files are missing. The application still works with your own videos.")
            return 0 if model_ok and not args.labels else 1
    return 0 if model_ok else 1


if __name__ == "__main__":
    sys.exit(main())
