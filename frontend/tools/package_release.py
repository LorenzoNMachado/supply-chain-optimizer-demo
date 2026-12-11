"""Package only the reviewed static distribution and attest its exact files."""

import argparse
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from stage import MANIFEST_SHA, ROOT, approved_assets


FRONTEND = ROOT / "frontend"
SITE = FRONTEND / "dist"
OUTPUT = ROOT / "runs/frontend/release"
COMPILED = re.compile(r"assets/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(?:js|css|woff2)\Z")
RESTRICTED = re.compile(
    rb"(?:gh[pousr]_[A-Za-z0-9_]{25,}|github_pat_[A-Za-z0-9_]{30,}|hf_[A-Za-z0-9]{25,}|"
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|https?://[^/\s:@]+:[^/\s@]+@|"
    rb"[A-Za-z]:[\\/]+Users[\\/]|/home/[a-zA-Z0-9_.-]+/)"
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def checked_members():
    approved = approved_assets()
    emitted = {"index.html", "RELEASE.json", "THIRD-PARTY-LICENSES.txt", "SITE-SHA256SUMS"}
    files = {}
    for path in sorted(SITE.rglob("*")):
        require(not path.is_symlink(), f"Unexpected symlink: {path.name}")
        if path.is_dir():
            continue
        name = path.relative_to(SITE).as_posix()
        require(name in approved or name in emitted or COMPILED.fullmatch(name), f"Unexpected release path: {name}")
        value = path.read_bytes()
        if not name.endswith(".woff2"):
            value.decode("utf-8")
            require(not RESTRICTED.search(value), f"Restricted material detected in: {name}")
        files[name] = value

    require(emitted | approved.keys() <= files.keys(), "Candidate is missing required files")
    for name, original in approved.items():
        require(files[name] == original, f"Approved evidence or attribution differs: {name}")
    version = json.loads((FRONTEND / "package.json").read_bytes())["version"]
    require(re.fullmatch(r"\d+\.\d+\.\d+", version) is not None, "Expected a stable release version")
    receipt = json.loads(files["RELEASE.json"])
    require(receipt == {"application_version": version, "status": "stable",
                        "evidence_version": "0.3.0", "evidence_manifest_sha256": MANIFEST_SHA}, "Candidate receipt differs")
    declared = {}
    for row in files["SITE-SHA256SUMS"].decode("ascii").splitlines():
        checksum, name = row.split("  ", 1)
        require(name not in declared and PurePosixPath(name).as_posix() == name, "Invalid site checksum path")
        declared[name] = checksum
    require(declared == {name: digest(value) for name, value in files.items() if name != "SITE-SHA256SUMS"},
            "Candidate site checksum inventory differs")
    return version, files


def verify_zip(path, files):
    with ZipFile(path) as archive:
        require(archive.namelist() == sorted(files) and archive.testzip() is None, "ZIP inventory or CRC check failed")
        for item in archive.infolist():
            require(not item.comment and not item.extra and archive.read(item) == files[item.filename], f"ZIP member differs: {item.filename}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Verify the existing ZIP and its receipt")
    args = parser.parse_args()
    version, files = checked_members()
    archive = OUTPUT / f"optimizer-workspace-v{version}.zip"
    if not args.verify:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=OUTPUT) as scratch:
            target = Path(scratch) / archive.name
            with ZipFile(target, "x") as package:
                for name, payload in sorted(files.items()):
                    item = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                    item.create_system, item.external_attr = 3, 0o644 << 16
                    package.writestr(item, payload, compress_type=ZIP_DEFLATED, compresslevel=9)
            verify_zip(target, files)
            if archive.exists():
                require(archive.read_bytes() == target.read_bytes(), "An existing release has different bytes")
            else:
                target.rename(archive)
    verify_zip(archive, files)
    checksum = f"{digest(archive.read_bytes())}  {archive.name}\n{digest(files['RELEASE.json'])}  RELEASE.json\n".encode("ascii")
    for name, payload in (("SHA256SUMS", checksum), ("RELEASE.json", files["RELEASE.json"])):
        path = OUTPUT / name
        if args.verify or path.exists():
            require(path.read_bytes() == payload, f"External release receipt differs: {name}")
        else:
            path.write_bytes(payload)
    print(f"Verified {len(files)} ZIP members. {checksum.decode('ascii').splitlines()[0]}")


if __name__ == "__main__":
    main()
