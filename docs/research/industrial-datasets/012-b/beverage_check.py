
"""Reconcile Table 6 independently against the matching G1 workbook."""

import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal as D
from itertools import permutations
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import openpyxl

from fresh_acquire import ROOT, sha256, write_json

PRODUCTS = ("Orange", "Passion Fruit", "Grape", "Strawberry", "Pineapple")
CENT = D("0.01")


def read_lots(article):
    root = ET.parse(article).getroot()
    table = next(t for t in root.findall(".//table-wrap") if t.findtext("label") == "Table 6")
    flavor = None
    lots = []
    for row_number, row in enumerate(table.findall("table/tbody/tr"), start=1):
        label, *cells = ["".join(cell.itertext()).strip() for cell in row.findall("td")]
        if len(cells) != 8:
            raise ValueError("Expected eight period/line cells")
        if label == "Passion":
            flavor = "Passion Fruit"
        elif label not in {"", "Fruit"}:
            flavor = label
        if flavor not in PRODUCTS:
            raise ValueError(f"Unexpected product {label!r}")
        for col, cell in enumerate(cells):
            if not cell:
                continue
            match = re.fullmatch(r"(\d+) \((\d+\.\d{2})\)", cell)
            if match is None:
                raise ValueError(f"Unexpected lot cell {cell!r}")
            count, amount = match.groups()
            lots.extend((flavor, col // 2 + 1, col % 2 + 1, row_number, k, D(amount))
                        for k in range(1, int(count) + 1))
    return lots


def read_case(workbook, sheet="G1-7"):
    excel = openpyxl.load_workbook(workbook, read_only=True, data_only=True)
    rows = list(excel[sheet].values)
    excel.close()
    products, lines, periods = (int(rows[i][2]) for i in (3, 4, 5))

    def block(label, n, width, skip=2):
        row, col = next((i, j) for i, r in enumerate(rows) for j, x in enumerate(r) if x == label)
        return [[D(str(x)) for x in r[col:col + width]] for r in rows[row + skip:row + skip + n]]

    return {"periods": periods, "lines": lines, "quantities": block("d_jt", products, periods),
            "rates": [r[0] for r in block("s_m", lines, 1, 1)], "capacities": block("cap_mt", lines, periods),
            "properties": block("p_j", products, 5, 1),
            "setups": [block(x, products, products) for x in ("b^I_ij", "b^II_ij")],
            "change_weights": block("c_ij", products, products),
            "clean_weight": D(str(rows[9][2])),
            "max_slots": block("O_mt", lines, periods),
            "max_temporal_slots": [block(x, lines, periods) for x in ("Q^I_mt", "Q^II_mt")],
            "prep_minutes": D(str(rows[8][2])),
            "cleaning_minutes": [D(str(rows[i][2])) for i in (6, 7)],
            "cleaning_limits_minutes": [D(str(rows[i][2])) for i in (10, 11)]}


def reconcile(case, lots):
    cells = defaultdict(lambda: D(0))
    counts = Counter()
    for product, week, line, _, _, volume in lots:
        if (product not in PRODUCTS or week not in range(1, case["periods"] + 1)
                or line not in range(1, case["lines"] + 1) or not volume.is_finite() or volume <= 0):
            raise ValueError("Invalid product, period, line or volume")
        cells[product, week] += volume
        counts[product, week] += 1

    def mass_error(order):
        return sum(abs(cells[p, t] - case["quantities"][j][t - 1])
                   for j, p in enumerate(order) for t in range(1, case["periods"] + 1))

    ranking = sorted((mass_error(order), order) for order in permutations(PRODUCTS))
    if ranking[0][0] == ranking[1][0]:
        raise ValueError("Unnamed workbook product order is ambiguous")
    order = ranking[0][1]
    indexes = {p: j for j, p in enumerate(order)}
    comparisons = []
    for j, product in enumerate(order):
        factor, lower, upper, *_ = case["properties"][j]
        for t in range(1, case["periods"] + 1):
            n = counts[product, t]
            raw, printed = case["quantities"][j][t - 1], cells[product, t]
            amounts = [lot[-1] for lot in lots if lot[:2] == (product, t)]
            intervals = [(max(x * factor, lower), min((x + CENT) * factor, upper)) for x in amounts]
            monthly_balance_within_bounds = (
                all(lo <= hi for lo, hi in intervals)
                and sum(lo for lo, _ in intervals) <= raw * factor <= sum(hi for _, hi in intervals)
            )
            comparisons.append({
                "product": product, "period": t, "lots": n, "workbook_native": raw, "printed": printed,
                "printed_if_packs_liters": printed * factor, "workbook_if_packs_liters": raw * factor,
                "printed_minus_native": printed - raw, "one_cent_envelope": abs(printed - raw) <= n * CENT,
                "strict_truncation_envelope": printed <= raw <= printed + n * CENT,
                "exact_due_volume_and_bounded_lots_in_joint_envelope": monthly_balance_within_bounds,
            })
    scenarios = {}
    for convert in (False, True):
        resources, violations, hard_fails = [], [], []
        for t in range(1, case["periods"] + 1):
            for m in range(1, case["lines"] + 1):
                selected = [lot for lot in lots if lot[1:3] == (t, m)]
                present = {indexes[lot[0]] for lot in selected}
                minimum_transitions = []
                for setup in case["setups"]:
                    candidates = [setup[i][j] for i in present for j in present if i != j]
                    minimum_transitions.append((len(present) - 1) * min(candidates) if candidates else D(0))
                fill_volume = D(0)
                tolerance_sum = D(0)
                for flavor, _, _, _, _, amount in selected:
                    factor, lower, upper, *_ = case["properties"][indexes[flavor]]
                    factor = factor if convert else D(1)
                    liters, tolerance = amount * factor, CENT * factor
                    fill_volume += liters
                    tolerance_sum += tolerance
                    if liters + tolerance < lower or liters - tolerance > upper:
                        violations.append((flavor, t, m))
                cap = case["capacities"][m - 1][t - 1]
                prep = len(selected) * case["prep_minutes"]
                rate = case["rates"][m - 1]
                fill = fill_volume / rate
                prep_bound = prep + minimum_transitions[0]
                fill_bound = (fill_volume - tolerance_sum) / rate + minimum_transitions[1]
                if prep_bound > cap or fill_bound > cap:
                    hard_fails.append([t, m])
                resources.append({"period": t, "line": m, "lots": len(selected), "liters": fill_volume,
                                  "cap_min": cap, "prep_run_min": prep, "fill_run_min_L_min": fill,
                                  "fill_run_min_L_hour": fill * 60, "prep_lower_bound": prep_bound,
                                  "fill_lower_bound": fill_bound})
        label = "printed_as_packs" if convert else "printed_as_liters"
        scenarios[label] = {"lot_bound_violations": len(violations), "capacity_lower_bound_failures": hard_fails,
                            "lot_bound_failures_by_product": dict(Counter(x[0] for x in violations)),
                            "line_period_totals": resources}
    return {"product_order": order, "error_best": ranking[0][0], "error_next": ranking[1][0],
            "total_lots": len(lots), "printed_total": sum(cells.values()), "product_period": comparisons,
            "scenarios": scenarios, "unverified": ["timed inventory and backorders", "lot sequence",
            "actual product eligibility", "transition intervals", "cleaning resets and intervals",
            "tank-to-line dwell and synchronization", "initial clock and setup states"]}


def native_json(value):
    if isinstance(value, D):
        return str(value)
    if isinstance(value, dict):
        return {key: native_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [native_json(item) for item in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--article", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lots", type=Path, required=True)
    args = parser.parse_args()
    book = ROOT / "runs" / "012-a" / "raw" / "beverage" / "Dataset_G1.xlsx"
    if sha256(book) != "8f06954c2c88850041888cc0eb97ee25b8116661a0b7f3fe78c68c37d6fdb009":
        raise ValueError("Expected pinned beverage v1 workbook")
    if not args.lots.resolve().is_relative_to(ROOT / "runs"):
        raise ValueError("Write individual reconstructed lots only under ignored runs/")
    lots = read_lots(args.article)
    case = read_case(book)
    report = reconcile(case, lots)
    report["source_xml_sha256"] = sha256(args.article)
    factors = {p: case["properties"][j][0] for j, p in enumerate(report["product_order"])}
    args.lots.parent.mkdir(parents=True, exist_ok=True)
    with args.lots.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["product", "period", "line", "source_row", "lot_within_cell", "printed",
                         "liters_if_printed_is_packs"])
        for lot in lots:
            writer.writerow([*lot, lot[-1] * factors[lot[0]]])
    write_json(args.output, native_json(report))
    print(report["total_lots"], report["printed_total"], report["product_order"])


if __name__ == "__main__":
    main()
