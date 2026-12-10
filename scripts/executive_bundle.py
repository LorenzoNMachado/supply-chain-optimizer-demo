"""Build or verify the read-only executive evidence bundle without a solver."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
from math import isclose, isfinite
from pathlib import Path
import re
import shutil
from statistics import mean, stdev
import sys
from tempfile import TemporaryDirectory

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from supply_optimizer.industrial.sensitivity_integrity import (
    COUNTS, DIMENSIONS, EPISODE_FIELDS, POLICIES, WEEKS, equal, number, route_sets,
    validate_episode, validate_segments,
)


ASSETS = ("episodes.csv", "pairs.csv", "summary.csv", "sensitivity.csv", "frontier.csv", "segments.csv",
          "incremental.csv")
ARCHIVED_SHA256 = {
    "confirmatory-primary.csv": "99ada3203686eb4f3612a9b89c3515fd0ac5e09af2d911bcb82e1e3a53fb9577",
    "confirmatory-information.csv": "2f6e3cd590eb3560d0c799ba50a1c1a0822eafc27e8cf7224605106fe1e451d1",
    "historical-economics.csv": "612cf548baec38bbcb2cc84a787bfd06d1c88a29d9ddcd2a1f8264df7d187893",
}
ARCHIVE = tuple(ARCHIVED_SHA256)
SCHEMA = 1
VERIFIED_SCHEMA = 2
AUDITED_ARCHIVE = "476fc365b4b2f768a04e54e145fd2a6d6f47bfbb01522e32145c2e75d143b4a9"
INCUMBENT = (1, 2, 3, 1, 2)
INCREMENTS = {
    "reserve": ("long_callable", "long_reserve"),
    "one_lane_ablation": ("long_ablation", "long_full"),
    "reoptimized_premium": ("long_full", "long_premium"),
    "reoptimized_penalty_common_valuation": ("long_full", "long_low_penalty"),
}
VALUATIONS = (0., .25, .5, 1., 2.)
FEES = (0., 10_000., 25_000., 50_000., 100_000., 250_000., 500_000.)
CASES = {
    "normal_single", "normal_full", "half_outage_single", "full_outage_single",
    "long_full", "long_ablation", "long_callable", "long_reserve", "long_premium",
    "long_low_penalty", "long_no_stock", "long_high_stock",
}
T95 = (None, None, 12.706204736174694, 4.302652729749462, 3.1824463052837078,
       2.7764451051977934, 2.5705818356363146, 2.4469118511449786, 2.364624251592784)


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def archive_bytes(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_table(root, name):
    with (root / name).open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"missing or duplicate columns in {name}")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError(f"invalid row dimensions in {name}")
        return rows


def compare(actual, expected, label):
    number = float(actual)
    if not isfinite(number) or not isclose(number, expected, abs_tol=1e-7, rel_tol=1e-12):
        raise ValueError(f"unreconciled {label}: {number} versus {expected}")


def unique(rows, keys):
    grouped = {tuple(row[key] for key in keys): row for row in rows}
    if len(rows) != len(grouped):
        raise ValueError(f"duplicate keys at grain {keys}")
    return grouped


def episode_numbers(row):
    return {field: (None if value == "" else int(value) if field in COUNTS else float(value))
            if field in EPISODE_FIELDS else value for field, value in row.items()}


def ratio(value, denominator):
    return value / denominator if denominator else None


def compare_optional(actual, expected, field):
    if expected is None:
        equal(None if actual == "" else actual, expected, field)
    else:
        compare(actual, expected, field)


def _verify_pair(a, b, pair):
    differences = {
        "operating_gain": "operating_with_options", "penalty_gain": "modeled_penalty", "net_option_value": "total_with_options",
        "shortage_units_avoided": "lost_sales_units", "production_gain": "production_cost", "base_freight_gain": "base_freight",
        "activation_gain": "activation_cost", "holding_gain": "inventory_holding_cost",
    }
    expected = {name: a[field] - b[field] for name, field in differences.items()}
    units, lanes, hours = (b[name] for name in ("alternate_units", "qualified_lanes", "committed_hours"))
    gross = expected["net_option_value"] + b["reserve_cost"] + b["premium_cost"] + b["qualification_cost"]
    expected.update(
        fill_gain=b["fill_rate"] - a["fill_rate"], gross_option_value=gross,
        qualification_ceiling=gross if lanes else None, qualification_per_lane_ceiling=ratio(gross, lanes),
        premium_per_unit_ceiling=ratio(gross, units),
        premium_per_unit_after_fixed_fees=ratio(gross - b["qualification_cost"] - b["reserve_cost"], units),
        standby_hours_ceiling=ratio(gross - b["premium_cost"] - b["qualification_cost"], hours),
    )
    for field in ("alternate_units", "premium_cost", "qualification_cost", "reserve_cost",
                  "committed_hours", "released_reserve_hours", "used_reserve_hours"):
        expected[field] = b[field]
    if set(pair) != expected.keys() | {"case", "index"}:
        raise ValueError("unexpected pair ledger fields")
    for field, value in expected.items():
        compare_optional(pair[field], value, f"pair {field}")


def _verify_incremental(root, episodes, indices):
    table = unique(read_table(root, "incremental.csv"), ("comparison", "index"))
    if set(table) != {(name, index) for name in INCREMENTS for index in indices}:
        raise ValueError("incomplete incremental comparison identities")
    for (name, index), row in table.items():
        left, right = INCREMENTS[name]
        if (row["base"], row["treatment"]) != (left, right):
            raise ValueError("incorrect incremental comparison roles")
        a, b = (episodes[case, index, "flexible"] for case in (left, right))
        operating = a["operating_with_options"] - b["operating_with_options"]
        penalty = a["lost_sales_penalty"] - b["lost_sales_penalty"]
        gross = operating + penalty + b["reserve_cost"] - a["reserve_cost"]
        expected = {
            "net_value": operating + penalty, "operating_gain": operating, "penalty_gain": penalty,
            "fill_gain": b["fill_rate"] - a["fill_rate"], "volume_change": b["alternate_units"] - a["alternate_units"],
            "incremental_commitment_ceiling": ratio(gross, b["committed_hours"] - a["committed_hours"])
            if name == "reserve" else None,
        }
        if set(row) != {"comparison", "index", "base", "treatment"} | expected.keys():
            raise ValueError("unexpected incremental comparison fields")
        for field, value in expected.items():
            compare_optional(row[field], value, f"incremental {field}")


def _verify_capacity_schedule(segments, episodes, cases, indices):
    baseline = segments["normal_single", "fixed"]
    nominal = {plant: baseline["week_plant", f"1-{plant}"]["available_hours"] for plant in range(1, 4)}
    for (case, policy), rows in segments.items():
        design = cases[case]
        reserve = nominal[2] * design["reserve_fraction"] if policy == "flexible" else 0.
        declared = mean(episodes[case, index, policy]["reserve_hours_per_week"] for index in indices)
        equal(declared, reserve, "reserve commitment against baseline capacity")
        for week in range(1, WEEKS + 1):
            active = 9 <= week < 9 + design["duration"] and design["loss"] > 0.
            for plant, capacity in nominal.items():
                if active:
                    capacity = capacity * (1. - design["loss"]) if plant == 1 else capacity + reserve if plant == 2 else capacity
                actual = rows["week_plant", f"{week}-{plant}"]["available_hours"]
                equal(actual, capacity, "aggregated weekly release schedule")


def standby_break_even(root):
    """Report the validated per-block denominators and two distinct hourly estimands."""
    verify(root)
    root = Path(root)
    episodes = unique([episode_numbers(row) for row in read_table(root, "episodes.csv")], ("case", "index", "policy"))
    indices = json_file(root / "manifest.json")["study"]["indices"]
    comparisons = (
        ("incremental_reserve", "long_callable", "flexible"),
        ("combined_routes_and_reserve", "long_reserve", "fixed"),
    )
    result = {}
    for label, baseline, policy in comparisons:
        blocks = []
        for index in indices:
            left = episodes[baseline, str(index), policy]
            right = episodes["long_reserve", str(index), "flexible"]
            net = left["total_with_options"] - right["total_with_options"]
            gross = net + right["reserve_cost"] - left["reserve_cost"]
            hours = right["committed_hours"] - left["committed_hours"]
            blocks.append({"index": index, "gross_benefit": gross, "committed_hours": hours,
                           "released_hours": right["released_reserve_hours"] - left["released_reserve_hours"],
                           "used_hours": right["used_reserve_hours"] - left["used_reserve_hours"],
                           "net_benefit": net})
        result[label] = {
            "baseline": {"case": baseline, "policy": policy}, "treatment": {"case": "long_reserve", "policy": "flexible"},
            "mean_of_ratios_brl_per_hour": mean(row["gross_benefit"] / row["committed_hours"] for row in blocks),
            "ratio_of_totals_brl_per_hour": sum(row["gross_benefit"] for row in blocks)
            / sum(row["committed_hours"] for row in blocks), "blocks": blocks,
        }
    return {"scope": "paired development, frozen actions; gross of the standby fee", "comparisons": result}


def reconcile(root, study):
    cases = {case["name"]: case for case in study["cases"]}
    if (set(cases) != CASES or len(cases) != len(study["cases"])
            or type(study["weeks"]) is not int or study["weeks"] != WEEKS):
        raise ValueError("unexpected sensitivity cases or episode dimensions")
    for case in cases.values():
        for field in ("loss", "duration", "premium", "reserve_fraction", "reserve_price", "qualification", "penalty"):
            number(case[field], field)
        if (case["loss"] > 1 or not 0 <= case["reserve_fraction"] <= 1
                or type(case["duration"]) is not int or not 0 < case["duration"] <= WEEKS - 8
                or type(case["callable_only"]) is not bool):
            raise ValueError("invalid sensitivity exposure or route release options")
    indices = [str(index) for index in study["indices"]]
    if study["indices"] != list(range(300, 300 + len(indices))) or not 1 <= len(indices) <= 8:
        raise ValueError("unexpected sensitivity realization identities")
    expected = {(case, index) for case in cases for index in indices}
    pairs = unique(read_table(root, "pairs.csv"), ("case", "index"))
    episodes = unique([episode_numbers(row) for row in read_table(root, "episodes.csv")], ("case", "index", "policy"))
    if (study["status"] != "complete" or not expected or study["indices"] != study["completed_indices"]
            or study["namespace"] != "development" or set(pairs) != expected
            or set(episodes) != {(*key, side) for key in expected for side in POLICIES}
            or study["solver_calls"] != study["budget"]["reservation_per_block"] * len(indices)
            or not study["solver_calls"] <= study["reserved_calls"] <= study["budget"]["max_calls"]):
        raise ValueError("executive data requires complete paired coverage under the committed budget")
    groups = defaultdict(list)
    for key, pair in pairs.items():
        a, b = (episodes[(*key, side)] for side in POLICIES)
        for row in (a, b):
            _, alt = route_sets(cases[key[0]], row["policy"], INCUMBENT)
            validate_episode(row, cases[key[0]], alt)
        equal(a["demand_units"], b["demand_units"], "paired demand")
        _verify_pair(a, b, pair)
        for metric, value in pair.items():
            if metric not in ("case", "index") and value:
                groups[key[0], metric].append(float(value))
    summary = unique(read_table(root, "summary.csv"), ("case", "metric"))
    required = {"gross_option_value", "net_option_value", "operating_gain", "penalty_gain", "fill_gain",
                "shortage_units_avoided", "premium_per_unit_ceiling", "standby_hours_ceiling"}
    if set(summary) != {key for key in groups if key[1] in required}:
        raise ValueError("incomplete or unknown paired summaries")
    for key, row in summary.items():
        sample = groups[key]
        compare(row["n"], len(sample), "summary coverage")
        compare(row["mean"], mean(sample), "summary mean")
        compare(row["minimum"], min(sample), "sample minimum")
        compare(row["maximum"], max(sample), "sample maximum")
        compare(row["positive"], sum(value > 0. for value in sample), "positive count")
        if len(sample) > 1:
            compare(row["sd"], stdev(sample), "paired dispersion")
            width = T95[len(sample)] * stdev(sample) / len(sample)**.5
            compare(row["lower"], mean(sample) - width, "paired interval lower")
            compare(row["upper"], mean(sample) + width, "paired interval upper")
    sensitivity = unique(read_table(root, "sensitivity.csv"),
                         ("case", "valuation_multiplier", "additional_fee_per_lane"))
    levels = {(case, float(level), float(fee)) for case, level, fee in sensitivity}
    if len(levels) != len(sensitivity) or levels != {(case, val, fee) for case in cases for val in VALUATIONS for fee in FEES}:
        raise ValueError("incomplete accounting sensitivity")
    for (case, level, fee), row in sensitivity.items():
        outcomes = []
        for index in indices:
            a, b = (episodes[case, index, side] for side in ("fixed", "flexible"))
            outcomes.append(float(a["operating_with_options"]) - float(b["operating_with_options"])
                            + float(level) * (float(a["lost_sales_penalty"]) - float(b["lost_sales_penalty"]))
                            - float(fee) * float(b["qualified_lanes"]))
        for key, amount in (("n", len(outcomes)), ("mean", mean(outcomes)),
                            ("minimum", min(outcomes)), ("maximum", max(outcomes))):
            compare(row[key], amount, "revalued option gain")
    frontier = unique(read_table(root, "frontier.csv"), ("case", "policy"))
    if set(frontier) != {(case, side) for case in ("long_no_stock", "long_full", "long_high_stock")
                         for side in ("fixed", "flexible")}:
        raise ValueError("incomplete frontier")
    for key, row in frontier.items():
        case, side = key
        compare(row["n"], len(indices), "frontier coverage")
        for metric in ("operating_with_options", "fill_rate", "average_inventory", "lost_sales_units", "modeled_penalty",
                       "reserve_cost", "qualification_cost", "premium_cost"):
            compare(row[metric], mean(float(episodes[case, index, side][metric]) for index in indices), metric)
        cost, fill = float(row["operating_with_options"]), float(row["fill_rate"])
        dominated = any(float(x["operating_with_options"]) <= cost and float(x["fill_rate"]) >= fill and
                        (float(x["operating_with_options"]) < cost or float(x["fill_rate"]) > fill)
                        for x in frontier.values())
        if row["nondominated"] != str(not dominated):
            raise ValueError("frontier membership differs from cost and fill")
    segments = read_table(root, "segments.csv")
    cells = defaultdict(list)
    for row in segments:
        item = {key: value if key in {"case", "policy", "axis", "id"} else float(value)
                for key, value in row.items() if value != ""}
        if item["axis"] in ("plant", "dc", "sku"):
            item["id"] = int(item["id"])
        cells[item["case"], item["policy"]].append(item)
    if set(cells) != {(case, side) for case in cases for side in POLICIES}:
        raise ValueError("incomplete segment filters")
    checked_segments = {}
    for (case, side), rows in cells.items():
        routes, alternates = route_sets(cases[case], side, INCUMBENT)
        values = {field: mean(episodes[case, index, side][field] for index in indices)
                  for field in ("production_cost", "activation_cost", "freight_cost", "inventory_holding_cost",
                                "lost_sales_penalty", "lost_sales_units", "demand_units", "used_hours", "available_hours",
                                "average_inventory", "terminal_inventory", "decision_stability", "alternate_units")}
        checked_segments[case, side] = validate_segments(
            rows, values, routes, alternates, shape=DIMENSIONS, samples=len(indices))
    _verify_capacity_schedule(checked_segments, episodes, cases, indices)
    _verify_incremental(root, episodes, indices)
    return {"cases": len(cases), "indices": len(indices), "pairs": len(pairs), "episodes": len(episodes),
            "segments": len(segments)}


def verify(root):
    root = Path(root)
    manifest = json_file(root / "manifest.json")
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] not in (SCHEMA, VERIFIED_SCHEMA)
            or set(manifest.get("assets", ())) != set((*ASSETS, *ARCHIVE))
            or manifest["study"].get("schema_version") != manifest["schema_version"]):
        raise ValueError("unsupported or incomplete executive schema")
    source = manifest["study"]["source"]
    if source["dirty"] is not False or not isinstance(source["commit"], str) or not re.fullmatch("[0-9a-f]{40}", source["commit"]):
        raise ValueError("executive study requires a clean source revision")
    encoded_study = (json.dumps(manifest["study"], sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    if sha256(encoded_study).hexdigest() != manifest["study_manifest_sha256"]:
        raise ValueError("study manifest digest does not reconcile")
    if manifest["study"]["assets"] != {name: manifest["assets"][name] for name in ASSETS}:
        raise ValueError("executive assets conflict with the study manifest")
    if {name: manifest["assets"][name] for name in ARCHIVE} != ARCHIVED_SHA256:
        raise ValueError("confirmatory and historical asset digests differ from the verified archives")
    for name, expected in manifest["assets"].items():
        if checksum(root / name) != expected:
            raise ValueError(f"executive asset checksum mismatch: {name}")
    if reconcile(root, manifest["study"]) != manifest["coverage"]:
        raise ValueError("executive coverage differs from manifest")
    if manifest["schema_version"] == SCHEMA and checksum(root / "manifest.json") != AUDITED_ARCHIVE:
        raise ValueError("legacy executive evidence must match the pinned audited archive digest")
    return manifest["coverage"]


def build(study_root, archive_root, output):
    study_root, archive_root, output = map(Path, (study_root, archive_root, output))
    study_path = study_root / "manifest.json"
    study = json_file(study_path)
    if not study["status"] == "complete" or study["indices"] != study["completed_indices"]:
        raise ValueError("cannot publish an incomplete development study")
    if study["source"]["dirty"] is not False or not study["source"]["commit"]:
        raise ValueError("executive study must run from a clean source revision")
    if set(study["assets"]) != set(ASSETS) or any(
        checksum(study_root / name) != value for name, value in study["assets"].items()
    ):
        raise ValueError("study data does not match the run manifest")
    coverage = reconcile(study_root, study)
    manifest = {
        "schema_version": study["schema_version"], "study": study, "study_manifest_sha256": checksum(study_path),
        "coverage": coverage, "units": {"cash": "modeled BRL per 24-week episode", "service": "fraction of units",
                                        "capacity": "machine hours", "volume": "units"},
        "filters": {"case": [item["name"] for item in study["cases"]], "policy": ["fixed", "flexible"],
                    "axis": ["lane", "plant", "dc", "sku", "week_plant", "week_dc"]},
        "row_grain": {"episodes.csv": "case × realization × policy", "pairs.csv": "case × realization",
                      "summary.csv": "case × metric", "sensitivity.csv": "case × fee × shortage valuation",
                      "frontier.csv": "case × policy", "segments.csv": "case × policy × segment",
                      "incremental.csv": "comparison × realization"},
        "archived_context": {"synthetic_confirmation": "77 independent episodes per scenario, exact 006-B.2 bytes",
                             "oracle": "154 time limits; archived qualified numeric bounds only",
                             "historical": "one correlated historical path with simulated factory parameters",
                             "retail_attribution": "Daqing Chen, Online Retail II, UCI, CC BY 4.0",
                             "retail_source": "https://doi.org/10.24432/C5CG6D",
                             "release_checks": "See the 008-B.2 PR head for Windows and Linux CI"},
        "assets": {**study["assets"], **{name: sha256(archive_bytes(archive_root / name)).hexdigest() for name in ARCHIVE}},
    }
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        staged = Path(directory) / "bundle"
        staged.mkdir()
        for name in ASSETS:
            shutil.copyfile(study_root / name, staged / name)
        for name in ARCHIVE:
            (staged / name).write_bytes(archive_bytes(archive_root / name))
        (staged / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                             encoding="utf-8", newline="\n")
        verified = verify(staged)
        staged.rename(output)
    return verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    create = sub.add_parser("build")
    create.add_argument("study")
    create.add_argument("archive")
    create.add_argument("output")
    check = sub.add_parser("verify")
    check.add_argument("output")
    standby = sub.add_parser("standby")
    standby.add_argument("output")
    options = parser.parse_args()
    try:
        if options.operation == "verify":
            result = verify(options.output)
        elif options.operation == "standby":
            result = standby_break_even(options.output)
        else:
            result = build(options.study, options.archive, options.output)
        print(json.dumps(result, sort_keys=True, indent=2 if options.operation == "standby" else None))
    except (OSError, OverflowError, TypeError, KeyError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
