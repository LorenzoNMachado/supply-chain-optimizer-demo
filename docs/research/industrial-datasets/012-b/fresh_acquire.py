
"""Acquire pinned FreshRetailNet files by streamed, atomic verified download."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
RAW = ROOT / "runs" / "012-b" / "raw"
MANIFEST = json.loads((HERE / "fresh-sources.json").read_bytes())
PROTOCOL = json.loads((HERE / "protocol.json").read_bytes())


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_file(path, entry):
    if path.stat().st_size != entry["size"] or sha256(path) != entry["sha256"]:
        raise ValueError(f"Source integrity mismatch: {path.name}")


def fresh_paths(*, download=False):
    base = f"https://huggingface.co/datasets/{MANIFEST['dataset']}/resolve/{MANIFEST['revision']}"
    RAW.mkdir(parents=True, exist_ok=True)
    if not RAW.resolve().is_relative_to(ROOT / "runs"):
        raise ValueError("Source download must remain within the ignored runs directory")
    result = {}
    for entry in MANIFEST["files"]:
        dest = RAW / entry["name"]
        if not dest.resolve().is_relative_to(RAW.resolve()):
            raise ValueError("Source path escapes the raw directory")
        if download and not dest.exists():
            request = Request(f"{base}/{entry['relative_url']}", headers={"User-Agent": "FreshRetailNet-audit/1.0"})
            with tempfile.TemporaryDirectory(dir=RAW) as folder:
                temporary = Path(folder) / dest.name
                with urlopen(request, timeout=90) as response, temporary.open("wb") as stream:
                    shutil.copyfileobj(response, stream, length=1 << 20)
                check_file(temporary, entry)
                temporary.replace(dest)
        check_file(dest, entry)
        result[dest.name] = dest
    return result


def training_source():
    if MANIFEST["revision"] != PROTOCOL["dataset_revision"]:
        raise ValueError("Protocol and manifest revisions differ")
    expected = next(e for e in MANIFEST["files"] if e["name"] == "train.parquet")
    if expected["sha256"] != PROTOCOL["official_train_sha256"]:
        raise ValueError("Only the pinned training partition is admissible for modeling")
    path = RAW / expected["name"]
    check_file(path, expected)
    return path


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    print(f"Verified {len(fresh_paths(download=not parser.parse_args().verify_only))} source files.")
