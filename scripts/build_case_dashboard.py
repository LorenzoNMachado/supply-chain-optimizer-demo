"""Build or verify the v0.3.0 static evidence workspace."""

import argparse
from gzip import compress
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import build_dashboard as strategy
from industrial_evidence import audit, pinned, require, REVISION, RESULT_SHA, BASELINE_SHA, LOCK_SHA, STUDY
from retail_evidence import projection, ARCHIVE, PROTOCOL

ROOT = strategy.ROOT
VERSION = "0.3.0"
SOURCE = ROOT / "dashboard/cases"
EVIDENCE = ROOT / "docs/benchmarks/round-014-a"
INDUSTRIAL_SHA = "8f5055577cfbd16179f12f42e5bb1d52440801f54bb0a025ca4add1ccd27fe26"
RETAIL_SHA = "a50a5d9f30f4ecac5ff5a1bde1151060451914649bd420119eeeaa772cb36699"
WEB = ("index.html", "cases.css", "cases.js", "evidence.js", "industrial.js", "retail.js",
       "HOSTING.md", "ATTRIBUTION.md", "LICENSE")


def stage(output):
    industrial_b = pinned(EVIDENCE / "industrial.json", INDUSTRIAL_SHA)
    retail_b = pinned(EVIDENCE / "predictive.json", RETAIL_SHA)
    if (STUDY / "013-b/freshretailnet-official.json").is_file():
        require(retail_b == strategy.canonical(projection()), "Predictive projection differs from the sealed archive")
    industrial, retail = json.loads(industrial_b), json.loads(retail_b)
    output.mkdir()
    strategy.stage(output / "strategy")
    # The private and public v0.2 builds have different notices. The case shell supplies its own.
    for name in ("HOSTING.md", "LICENSE", "THIRD-PARTY-NOTICES.md"):
        (output / "strategy" / name).unlink(missing_ok=True)
    strategy_entry = output / "strategy/index.html"
    embedded = strategy_entry.read_bytes().replace(b'<body>', b'<body class="embedded-strategy">', 1)
    embedded = embedded.replace(b'  <script type="module"',
                                b'  <link rel="stylesheet" href="../cases.css">\n  <script type="module"', 1)
    require(b'<body class="embedded-strategy">' in embedded and b'href="../cases.css"' in embedded,
            "Strategy entry does not match the embedded presentation template")
    strategy_entry.write_bytes(embedded)
    for name in WEB:
        source = ROOT / "release/v0.3.0/ATTRIBUTION.md" if name == "ATTRIBUTION.md" else SOURCE / name
        (output / name).write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
    (output / ".nojekyll").touch()
    base = {"industrial": industrial_b, "predictive": retail_b, "brief": strategy.canonical({
        "schema": 1,
        "industrial": {"case": industrial["case"], "objective_reduction": industrial["objective_reduction"],
                       "demand_liters": industrial["plans"]["baseline"]["summary"]["due_liters"]},
        "predictive": {"series": retail["series"], "wape": retail["result"]["metrics"]["all"]["lgb_sales_stock_history"]["raw"]["wape_pct"],
                       "improvement_pp": retail["result"]["primary_wape_improvement_pp"]},
    })}
    for key, payload in base.items():
        (output / f"{key}.json").write_bytes(payload)
    receipt = strategy.canonical({
        "schema": 1, "version": VERSION, "audit_base": REVISION,
        "sources": {"industrial_result": RESULT_SHA, "industrial_comparator": BASELINE_SHA, "industrial_search": LOCK_SHA,
                    "retail_archive": ARCHIVE, "retail_protocol": PROTOCOL},
        "domains": {"industrial": "BR-BEVERAGE-G1-7", "predictive": "DINGDONG-FRESHRETAILNET",
                    "strategy": "SYNTHETIC-SUPPLY-CHAIN"},
        "assets": {key: {"path": f"{key}.json", "sha256": sha256(payload).hexdigest()} for key, payload in base.items()},
        "strategy": {"path": "strategy/evidence.json",
                     "sha256": sha256((output / "strategy/evidence.json").read_bytes()).hexdigest()},
    })
    (output / "manifest.json").write_bytes(receipt)
    (output / "case-pin.js").write_text(f'export default "{sha256(receipt).hexdigest()}";\n', encoding="utf-8", newline="\n")
    paths = ["index.html", "cases.css", "cases.js", "evidence.js", "case-pin.js", "manifest.json", "brief.json",
             "strategy/styles.css", "strategy/inter-latin.woff2", "strategy/model.js"]
    initial = sum(len(compress((output / name).read_bytes(), mtime=0)) for name in paths)
    require(initial < 200 * 1024, "Initial compressed client exceeds 200 KiB")
    return initial, sha256(receipt).hexdigest()


def members(folder):
    return {p.relative_to(folder).as_posix(): p for p in folder.rglob("*") if p.is_file()}


def package(folder, target):
    with ZipFile(target, "x") as archive:
        for name, path in sorted(members(folder).items()):
            entry = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.create_system, entry.external_attr = 3, 0o644 << 16
            archive.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)


def verify(folder, target):
    paths = members(folder)
    with ZipFile(target) as archive:
        require(sorted(archive.namelist()) == sorted(paths), "Release contains unexpected, missing or duplicate members")
        for name, path in paths.items():
            require(archive.read(name) == path.read_bytes(), f"Release member differs from the validated build: {name}")


def verify_checksums(folder, target):
    declared = target.with_name("SHA256SUMS").read_text(encoding="utf-8").splitlines()
    expected = [f"{sha256(p.read_bytes()).hexdigest()}  {name}" for p, name in (
        (target, target.name), (folder / "manifest.json", "manifest.json"))]
    require(declared == expected, "Release checksums differ from the package and manifest")
    require((target.parent / "manifest.json").read_bytes() == (folder / "manifest.json").read_bytes(),
            "Release manifest copy differs from the validated build")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    source = commands.add_parser("reconcile", help="Use existing private evidence without running either model")
    source.add_argument("--workbook", type=Path, required=True)
    source.add_argument("--seals", type=Path, required=True)
    source.add_argument("--output", type=Path, required=True)
    build = commands.add_parser("build", help="Build from vetted projections without any source datasets")
    build.add_argument("output", type=Path)
    mode = build.add_mutually_exclusive_group()
    mode.add_argument("--zip", type=Path)
    mode.add_argument("--verify-zip", type=Path)
    options = parser.parse_args()
    if options.command == "reconcile":
        data = {"industrial": audit(options.workbook), "predictive": projection(options.seals)}
        options.output.mkdir(parents=True, exist_ok=False)
        for key, document in data.items():
            payload = strategy.canonical(document)
            (options.output / f"{key}.json").write_bytes(payload)
            print(f"{key} {sha256(payload).hexdigest()}")
        return
    path = options.output
    require(not path.exists() and (not options.zip or not options.zip.exists()), "Use a fresh output directory and ZIP path")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temporary:
        staged = Path(temporary) / "site"
        initial, seal = stage(staged)
        if options.verify_zip:
            verify(staged, options.verify_zip)
            verify_checksums(staged, options.verify_zip)
        staged.rename(path)
    if options.zip:
        options.zip.parent.mkdir(parents=True, exist_ok=True)
        package(path, options.zip)
        print(f"ZIP SHA-256 {sha256(options.zip.read_bytes()).hexdigest()}")
    print(f"Manifest SHA-256 {seal}\nInitial gzip transfer {initial} bytes")


if __name__ == "__main__":
    main()
