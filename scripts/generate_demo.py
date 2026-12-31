"""Generate synthetic PDFs outside the repository, never overwrite existing files."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))
from test_extraction import synthetic_pdf
from test_comparison import REFERENCE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path, help="A new or empty directory outside the repository")
    args = parser.parse_args()
    target = args.directory.resolve()
    if target == ROOT or ROOT in target.parents:
        parser.error("choose a directory outside this repository")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        parser.error("choose a new or empty directory")
    target.mkdir(parents=True, exist_ok=True)
    reference = [f"{key}: {value}" for key, value in REFERENCE.items()]
    changed = REFERENCE | {"Revision": "002", "Storage Condition": "Dry area, 25 C"}
    samples = {
        "reference.pdf": synthetic_pdf(reference),
        "candidate-equal.pdf": synthetic_pdf(reference),
        "candidate-changed.pdf": synthetic_pdf([f"{key}: {value}" for key, value in changed.items()]),
        "candidate-missing.pdf": synthetic_pdf([f"{key}: {value}" for key, value in REFERENCE.items() if key != "Material Code"]),
        "candidate-unreadable.pdf": synthetic_pdf([""]),
    }
    for name, content in samples.items():
        with (target / name).open("xb") as f:
            f.write(content)
    print("Five synthetic PDFs created; no existing files overwritten.")


if __name__ == "__main__":
    main()
