from pathlib import Path
import json
import shutil

import pytest

from scripts import executive_bundle as bundle


EVIDENCE = Path("docs/benchmarks/round-008-b2/executive")


def test_offline_evidence_verifies():
    assert bundle.verify(EVIDENCE) == {
        "cases": 12, "indices": 8, "pairs": 96, "episodes": 192, "segments": 5640,
    }


def test_empty_and_incomplete_runs_cannot_be_published(tmp_path):
    with pytest.raises(FileNotFoundError):
        bundle.verify(tmp_path)
    (tmp_path / "manifest.json").write_text('{"status":"partial","indices":[300],"completed_indices":[]}',
                                            encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        bundle.build(tmp_path, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_rehashed_headline_still_must_reconcile(tmp_path):
    root = tmp_path / "executive"
    shutil.copytree(EVIDENCE, root)
    path = root / "summary.csv"
    content = path.read_text(encoding="utf-8").splitlines()
    fields = content[1].split(",")
    fields[content[0].split(",").index("mean")] = "1"
    content[1] = ",".join(fields)
    path.write_text("\n".join(content) + "\n", encoding="utf-8", newline="\n")
    manifest_path = root / "manifest.json"
    manifest = bundle.json_file(manifest_path)
    updated = bundle.checksum(path)
    manifest["assets"]["summary.csv"] = updated
    manifest["study"]["assets"]["summary.csv"] = updated
    data = (json.dumps(manifest["study"], sort_keys=True, indent=2) + "\n").encode("utf-8")
    manifest["study_manifest_sha256"] = bundle.sha256(data).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="summary mean"):
        bundle.verify(root)
