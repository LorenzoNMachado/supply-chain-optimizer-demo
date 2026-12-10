"""Validate archived evidence and stage a portable, reproducible dashboard."""

import argparse
import csv
from gzip import compress
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

import executive_bundle as evidence


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "docs/benchmarks/round-008-b2/executive"
HISTORY = ROOT / "docs/benchmarks/round-006-b2"
SOURCE = ROOT / "dashboard"
VERSION = "0.2.0"
RELEASE_BASE = "c13bd60b41708ca81b5b8f99e504d1486b3c4550"
INTEGRITY_REVISION = "9d56dbaa6dca304ff9fe6dff06118b687df38a68"
CONFIRMATORY_REVISION = "52c22383df239c17470abfa8a3b247402a9536fb"
ALLOWLIST = ("index.html", "styles.css", "app.js", "model.js", "views.js", "charts.js", "HOSTING.md",
             "inter-latin.woff2", "inter-OFL.txt")
RELEASE_NOTICES = ("LICENSE", "THIRD-PARTY-NOTICES.md")
PINNED = {
    "confirmatory-policy-means.csv": "4302e17a16cc2c2f2b88f3ae0381703aa97fa266ffdb304b4703fd03885b0d09",
    "retail-lineage.json": "0ee13cee9976ed3c6285db24db948176c00477e386ae4134c065546b6a25036c",
    "forecast-test.csv": "4809fdbde9d5a273b30dcbd9f9c70c8027f062ad2cf4ef9b53cde7130aa05daf",
}


def canonical(document):
    return (json.dumps(document, ensure_ascii=True, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode()


def pick(row, labels, fields):
    return {key: row[key] for key in labels} | {
        key: float(row[key]) if row[key] != "" else None for key in fields
    }


def project(asset, labels, fields, folder=BUNDLE):
    return [pick(row, labels, fields) for row in evidence.read_table(folder, asset)]


def classify_routes(case, policy):
    allowed, alternates = evidence.route_sets(case, policy, evidence.INCUMBENT)
    return {f"{plant}-{dc}": "alternative" if (plant, dc) in alternates else "incumbent"
            for plant, dc in sorted(allowed)}


def build_payloads():
    if evidence.verify(BUNDLE) != {"cases": 12, "indices": 8, "pairs": 96, "episodes": 192, "segments": 5640}:
        raise ValueError("unexpected audited dashboard coverage")
    for name, digest in PINNED.items():
        if sha256(evidence.archive_bytes(HISTORY / name)).hexdigest() != digest:
            raise ValueError(f"unexpected audited source digest: {name}")
    manifest = evidence.json_file(BUNDLE / "manifest.json")
    primary = project("confirmatory-primary.csv", ("scenario", "contrast", "metric"),
                      ("mean", "lower", "upper", "n", "mean_reference", "mean_relative_effect"))
    means = project("confirmatory-policy-means.csv", ("scenario", "variant"),
                    ("realized_operating_cost", "lost_sales_penalty", "total_realized_modeled_cost", "fill_rate"),
                    HISTORY)
    policies = {(row["scenario"], row["variant"]): row for row in means}
    for row in primary:
        left, right = row["contrast"].split("-")
        metric = row["metric"]
        treatment, control = (policies[row["scenario"], side][metric] for side in (left, right))
        if not isclose(treatment - control, row["mean"], abs_tol=1e-7) or row["n"] != 77:
            raise ValueError("confirmatory policy means do not reconcile")
    standby = evidence.standby_break_even(BUNDLE)
    checked = evidence.json_file(ROOT / "docs/benchmarks/round-010-b1/standby-break-even.json")
    if standby != checked:
        raise ValueError("the audited standby exhibit does not reconcile")
    common = {
        "primary": primary, "means": means, "standby": standby,
        "cases": manifest["study"]["cases"], "coverage": manifest["coverage"], "events": manifest["study"]["event_calendar"],
        "route_classes": {case["name"]: {policy: classify_routes(case, policy) for policy in ("fixed", "flexible")}
                          for case in manifest["study"]["cases"]},
        "frontier": [{**row, "nondominated": row["nondominated"] == "True"} for row in
                     project("frontier.csv", ("case", "policy", "nondominated"),
                             ("operating_with_options", "fill_rate", "average_inventory", "lost_sales_units", "modeled_penalty", "n"))],
        "summary": project("summary.csv", ("case", "metric"), ("mean", "n", "lower", "upper")),
    }
    development = project("episodes.csv", ("case", "index", "policy"),
                          ("realized_operating_cost", "operating_with_options", "lost_sales_penalty", "modeled_penalty",
                           "total_with_options", "fill_rate", "lost_sales_units", "alternate_units", "qualified_lanes",
                           "committed_hours", "released_reserve_hours", "used_reserve_hours", "reserve_cost",
                           "qualification_cost", "premium_cost", "production_cost", "available_hours", "used_hours"))
    for row in development:
        row["index"] = int(row["index"])
    history = {
        "economics": [row for row in project("historical-economics.csv", ("partition", "scenario", "method", "variant"),
                                            ("forecast_wape", "forecast_mae", "fill_rate", "lost_sales_penalty",
                                             "total_realized_modeled_cost", "realized_operating_cost"))
                      if row["variant"] in ("A1", "B1", "C1")],
        "scores": [row for row in project("forecast-test.csv", ("method",), ("lead", "mae", "wape"), HISTORY)
                   if row["lead"] == 1],
    }
    lineage = evidence.json_file(HISTORY / "retail-lineage.json")
    history["coverage"] = {key: lineage["design"][key] for key in ("train", "validation", "test")}
    train, validation = (history["coverage"][key] for key in ("train", "validation"))
    weeks = lineage["week_start"]
    history["windows"] = {"validation": [weeks[train], weeks[train + validation - 1]],
                          "test": [weeks[train + validation], weeks[-1]]}
    history["missing"] = [date for date, n in zip(lineage["week_start"], lineage["observed_days_per_week"], strict=True) if not n]
    layout = {}
    for row in evidence.read_table(BUNDLE, "segments.csv"):
        fields = {key: round(float(value), 7) for key, value in row.items()
                  if key not in {"case", "policy", "axis", "id", "n"} and value != ""}
        shape = layout.setdefault(row["case"], {}).setdefault(row["policy"], {}).setdefault(row["axis"], [])
        shape.append({"id": row["id"], **fields})
    return manifest, {"overview": common, "development": development, "network": layout, "historical": history}


def stage(output):
    manifest, datasets = build_payloads()
    output.mkdir()
    for name in ALLOWLIST:
        content = (SOURCE / name).read_bytes()
        if not name.endswith(".woff2"):
            content = content.replace(b"\r\n", b"\n")
        (output / name).write_bytes(content)
    for name in RELEASE_NOTICES:
        (output / name).write_bytes((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
    (output / ".nojekyll").touch()
    assets = {}
    for key, content in datasets.items():
        path = f"{key}.json"
        data = canonical(content)
        (output / path).write_bytes(data)
        assets[key] = {"path": path, "sha256": sha256(data).hexdigest()}
    receipt = {
        "schema": 1, "version": VERSION, "release_base": RELEASE_BASE, "integrity_revision": INTEGRITY_REVISION,
        "confirmatory_revision": CONFIRMATORY_REVISION, "development_revision": manifest["study"]["source"]["commit"],
        "interface_release": VERSION, "interface_base": "a27fb0737236fe4080f070ddd29d55aaed41e030",
        "archive_manifest_sha256": evidence.AUDITED_ARCHIVE, "archive_assets": manifest["assets"] | PINNED, "assets": assets,
    }
    seal = canonical(receipt)
    (output / "evidence.json").write_bytes(seal)
    (output / "evidence-pin.js").write_text(
        f'export const releaseEvidenceSha256 = "{sha256(seal).hexdigest()}";\n', encoding="utf-8", newline="\n")
    initial = ("index.html", "styles.css", "app.js", "model.js", "views.js", "charts.js", "inter-latin.woff2",
               "evidence-pin.js", "evidence.json", "overview.json")
    total = sum(len(compress((output / name).read_bytes(),mtime=0)) for name in initial)
    if total > 200 * 1024:
        raise ValueError("initial compressed dashboard payload exceeds 200 KiB")
    return total


def package(folder, zip_path):
    with ZipFile(zip_path, "x", compression=ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(folder.iterdir()):
            member = ZipInfo(path.name, date_time=(2026, 1, 1, 0, 0, 0))
            member.compress_type = ZIP_DEFLATED
            member.create_system = 3
            member.external_attr = 0o644 << 16
            archive.writestr(member, path.read_bytes(), compresslevel=9)


def verify_package(folder, zip_path):
    expected = sorted(path.name for path in folder.iterdir())
    with ZipFile(zip_path) as archive:
        if sorted(archive.namelist()) != expected:
            raise ValueError("dashboard package has missing, duplicate or unexpected members")
        for name in expected:
            if archive.read(name) != (folder / name).read_bytes():
                raise ValueError(f"dashboard package member differs from validated build: {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--zip", type=Path)
    mode.add_argument("--verify-zip", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.zip and args.zip.exists():
        parser.error("use a new output directory and package path")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with TemporaryDirectory(dir=args.output.parent) as tmp:
            staged = Path(tmp) / "dashboard"
            payload = stage(staged)
            if args.verify_zip:
                verify_package(staged, args.verify_zip)
            staged.rename(args.output)
        if args.zip:
            args.zip.parent.mkdir(parents=True, exist_ok=True)
            package(args.output, args.zip)
            print(f"SHA-256 {sha256(args.zip.read_bytes()).hexdigest()}")
        print(f"Dashboard staged at {args.output}. Initial gzip payload {payload} bytes.")
    except (OSError, KeyError, ValueError, BadZipFile) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
