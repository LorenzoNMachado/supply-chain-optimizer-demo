"""Copy the approved static evidence and notices into the stable Vite build."""

from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "runs/frontend/evidence"
RELEASE = ROOT / "release/v0.3.0/optimizer-executive-v0.3.0.zip"
ZIP_SHA = "8571e4413da48c2a059c470fd6d8738173cbd537e98c58b588b00dffe3525fa8"
MANIFEST_SHA = "14d18afb2f053a312c7831e7779c8529c2354acfdf4519aa1560f48b49828360"


def checked(archive, path, digest):
    payload = archive.read(path)
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"Evidence checksum mismatch: {path}")
    return payload


def approved_assets():
    if sha256(RELEASE.read_bytes()).hexdigest() != ZIP_SHA:
        raise ValueError("The source ZIP differs from the approved v0.3.0 release")
    with ZipFile(RELEASE) as archive:
        assets = {"manifest.json": checked(archive, "manifest.json", MANIFEST_SHA)}
        receipt = json.loads(assets["manifest.json"])
        for entry in [*receipt["assets"].values(), receipt["strategy"]]:
            path = entry["path"]
            assets[path] = checked(archive, path, entry["sha256"])
        strategy = json.loads(assets["strategy/evidence.json"])
        for entry in strategy["assets"].values():
            path = "strategy/" + entry["path"]
            assets[path] = checked(archive, path, entry["sha256"])
        for name in ("LICENSE", "ATTRIBUTION.md", "strategy/inter-OFL.txt"):
            assets[name] = archive.read(name)
        notice = assets["ATTRIBUTION.md"]
        for original, corrected in (
            (b"[Upstream](https://github.com/rsms/inter/blob/master/LICENSE.txt)",
             b"[SIL Open Font License](https://openfontlicense.org/open-font-license-official-text/)"),
            (b"[Hosting](HOSTING.md)",
             b"[v0.3.0 hosting notice](https://github.com/LorenzoNMachado/supply-chain-optimizer-demo/blob/v0.3.0/dashboard/cases/HOSTING.md)"),
        ):
            if notice.count(original) != 1:
                raise ValueError("The archived attribution format has changed")
            notice = notice.replace(original, corrected)
        assets["ATTRIBUTION.md"] = notice
    return assets


def main():
    assets = approved_assets()
    for file in TARGET.rglob("*"):
        if file.is_file() and file.relative_to(TARGET).as_posix() not in assets:
            raise ValueError(f"Unexpected file in evidence staging directory: {file.name}")
    for name, data in assets.items():
        target = TARGET / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    print(f"Staged {len(assets)} reviewed evidence and notice files")


if __name__ == "__main__":
    main()
