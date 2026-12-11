
"""Bounded, deterministic G1-7 due-week heuristic with an independent witness gate."""

import argparse
from collections import defaultdict
from dataclasses import asdict
from fractions import Fraction as Q
import json
from math import ceil
from pathlib import Path

from beverage_check import read_case
from fresh_acquire import ROOT, sha256, write_json
from timed_witness import StageEvent, verify_timed

BOOK = ROOT / "runs/012-a/raw/beverage/Dataset_G1.xlsx"
EXPECTED = "8f06954c2c88850041888cc0eb97ee25b8116661a0b7f3fe78c68c37d6fdb009"


def allocate(case, week):
    """Make minimum feasible lot counts, then balance estimated filling time."""
    rates = [Q(x) for x in case["rates"]]
    lines = [[] for _ in rates]
    work = [Q(0) for _ in rates]
    batches = []
    for p, (ratio, minimum, maximum, *_) in enumerate(case["properties"]):
        due = Q(case["quantities"][p][week - 1]) * Q(ratio)
        if not due:
            continue
        count = ceil(due / Q(maximum))
        liters = due / count
        if liters < minimum:
            raise ValueError("Demand cannot be divided into feasible equal lots")
        batches.extend([(p, liters)] * count)
    for p, qty in sorted(batches, key=lambda lot: (-lot[1], lot[0])):
        line = min(range(len(lines)), key=lambda i: (work[i] + qty / rates[i], i))
        work[line] += qty / rates[line]
        lines[line].append((p, qty))
    return lines


def resource_schedule(case, week, line, batches, setup, preferred_order):
    events = []
    end, clean = [Q(0), Q(0)], [Q(0), Q(0)]
    durations = list(map(Q, case["cleaning_minutes"]))
    thresholds = list(map(Q, case["cleaning_limits_minutes"]))
    prep_duration = Q(case["prep_minutes"])
    rate = Q(case["rates"][line - 1])
    setup = list(setup)

    def add(stage, kind, start, finish, product=None, lot=None, quantity=Q(0)):
        events.append(StageEvent(stage + 1, line, week, kind, start, finish, product, lot, quantity))

    for i in (0, 1):
        add(i, "clean", Q(0), durations[i])
        end[i] = clean[i] = durations[i]
    batches = sorted(batches, key=lambda lot: (preferred_order.index(lot[0]), -lot[1]))
    for n, (p, qty) in enumerate(batches, start=1):
        for i in (0, 1):
            if p != setup[i]:
                previous = end[i]
                end[i] += Q(case["setups"][i][setup[i]][p])
                add(i, "changeover", previous, end[i], p)
                setup[i] = p
        partial = [prep_duration, qty / rate]
        # Monotone earliest-start correction. Optional cleans can shift either stage;
        # once required, a clean is placed just before that stage's next run.
        need = [False, False]
        while True:
            fill_start = max(end[0] + prep_duration + (durations[0] if need[0] else 0),
                             end[1] + (durations[1] if need[1] else 0))
            more = [need[0] or fill_start - clean[0] > thresholds[0],
                    need[1] or fill_start + partial[1] - clean[1] > thresholds[1]]
            if more == need:
                break
            need = more
        starts = [fill_start - prep_duration, fill_start]
        for i, start in enumerate(starts):
            if need[i]:
                add(i, "clean", start - durations[i], start)
                clean[i] = start
            add(i, "run", start, start + partial[i], p, f"{week}-{line}-{n}", qty)
        end[:] = [fill_start, fill_start + partial[1]]
    return events, setup


def construct(case):
    from itertools import permutations

    actual = dict(case["opening_products"])
    all_events, initial = [], {}
    tried = 0
    for week in range(1, case["periods"] + 1):
        for line, batches in enumerate(allocate(case, week), start=1):
            if not batches:
                continue
            for i in (1, 2):
                initial[i, line, week] = actual[i, line], None
            options = []
            for order in permutations(sorted({p for p, _ in batches})):
                events, final = resource_schedule(case, week, line, batches,
                                                  [actual[i, line] for i in (1, 2)], order)
                tried += 1
                # Comparator ranks only deterministic end times among grouped orders.
                options.append((max(e.end for e in events), order, events, final))
            _, _, events, final = min(options, key=lambda x: (x[0], x[1]))
            all_events.extend(events)
            for i, product in enumerate(final, start=1):
                actual[i, line] = product
    return all_events, initial, tried


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--output", type=Path)
    operation.add_argument("--verify", type=Path, help="Verify saved intervals without building a new schedule")
    args = parser.parse_args()
    if sha256(BOOK) != EXPECTED:
        raise ValueError("The pinned G1 workbook is required")
    case = read_case(BOOK)
    case["opening_products"] = {(stage, line): 0 for stage in (1, 2) for line in range(1, case["lines"] + 1)}
    case["eligible_pairs"] = {p: list(range(1, case["lines"] + 1)) for p in range(len(case["properties"]))}
    if args.verify:
        saved = json.loads(args.verify.read_bytes())
        if saved["source_workbook_sha256"] != EXPECTED or saved["case"] != "G1-7":
            raise ValueError("Witness and case identity disagree")
        events = [StageEvent(**(row | {name: Q(row[name]) for name in ("start", "end", "volume")}))
                  for row in saved["events"]]
        opening = {(r["stage"], r["line"], r["week"]): (r["product"], r["last_clean"]) for r in saved["opening"]}
        if len(opening) != len(saved["opening"]):
            raise ValueError("Duplicate opening record")
        report = verify_timed(events, case, opening)
        lot_count = sum(e.stage == 2 and e.kind == "run" for e in events)
        if report != saved["verification"] or lot_count != saved["lot_count"]:
            raise ValueError("Stored witness summary disagrees with independent verification")
        print(f"Verified {lot_count} lots: {report['state']}.")
        if report["state"] != "valid_in_declared_scope":
            raise SystemExit(1)
        return
    events, initial, trials = construct(case)
    report = verify_timed(events, case, initial)
    witness = []
    for e in events:
        row = asdict(e)
        row.update(start=str(e.start), end=str(e.end), volume=str(e.volume))
        witness.append(row)
    output = {"case": "G1-7", "source_workbook_sha256": EXPECTED, "group_orders_tried": trials,
              "lot_count": sum(e.stage == 2 and e.kind == "run" for e in events),
              "opening": [{"stage": s, "line": m, "week": t, "product": p, "last_clean": h}
                          for (s, m, t), (p, h) in sorted(initial.items())],
              "events": witness, "verification": report}
    write_json(args.output, output)
    print(trials, output["lot_count"], report["state"], report["violations"],
          report["objective_weights"], report["resource_ends_min"])
    if report["state"] != "valid_in_declared_scope":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
