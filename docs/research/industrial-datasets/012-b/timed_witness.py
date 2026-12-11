
"""Independent interval audit of the declared two-stage planning scope.

Opening setup carries across weeks. A full cleaning is paid at each active
weekly opening. Only recorded full cleaning resets hygiene. A one-lot buffer
receives a prepared lot at filling start and remains occupied until filling ends.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction as Q


@dataclass(frozen=True)
class StageEvent:
    stage: int
    line: int
    week: int
    kind: str
    start: Q
    end: Q
    product: int | None = None
    lot: str | None = None
    volume: Q = Q(0)


def verify_timed(events, case, initial):
    """Check rational-time events and reconstruct all demand-boundary balances."""
    if not events:
        return {"state": "unverified", "violations": ["missing_timestamped_witness"]}
    tracks, runs = defaultdict(list), defaultdict(dict)
    products = range(len(case["properties"]))
    lines, weeks = range(1, case["lines"] + 1), range(1, case["periods"] + 1)
    violations = set()
    strict = "opening_products" in case
    changeovers, cleaning, endings = {}, Counter(), {}
    for e in events:
        if (type(e.start) not in {int, Q} or type(e.end) not in {int, Q}
                or type(e.volume) not in {int, Q} or e.start < 0 or e.end <= e.start):
            violations.add("invalid_timestamp_or_volume_type")
            continue
        if (any(type(x) is not int for x in (e.stage, e.line, e.week))
                or e.stage not in {1, 2} or e.line not in lines or e.week not in weeks
                or e.kind not in {"run", "changeover", "clean"}):
            violations.add("invalid_event_identity")
            continue
        tracks[e.stage, e.line, e.week].append(e)

    configured_previous = dict(case.get("opening_products", {}))
    if any(key not in tracks for key in initial):
        violations.add("opening_without_activity")
    if strict and set(configured_previous) != {(stage, line) for stage in (1, 2) for line in lines}:
        return {"state": "violated", "violations": ["missing_horizon_opening_setup"]}
    for stage in (1, 2):
        for line in lines:
            for week in weeks:
                key = (stage, line, week)
                track = sorted(tracks.get(key, ()), key=lambda e: (e.start, e.end))
                if not track:
                    if key in initial:
                        violations.add("opening_without_activity")
                    continue
                if key not in initial:
                    violations.add("unknown_opening_clock_or_setup")
                    continue
                entry = initial[key]
                if not isinstance(entry, (tuple, list)) or len(entry) != 2:
                    violations.add("invalid_opening_clock_or_setup")
                    continue
                configured, last_clean = entry
                if (type(configured) is not int or configured not in products
                        or (last_clean is not None and (type(last_clean) not in {Q, int} or last_clean > 0))):
                    violations.add("invalid_opening_clock_or_setup")
                    continue
                if strict:
                    if configured != configured_previous[stage, line] or last_clean is not None:
                        violations.add("opening_state_does_not_follow_prior_week")
                    if track[0].kind != "clean" or track[0].start != 0:
                        violations.add("missing_weekly_opening_clean")
                limit = Q(case["capacities"][line - 1][week - 1])
                hygiene = Q(case["cleaning_limits_minutes"][stage - 1])
                previous_end = Q(0)
                for e in track:
                    duration = e.end - e.start
                    if e.start < previous_end or e.end > limit:
                        violations.add("overlap_or_capacity")
                    previous_end = max(previous_end, e.end)
                    if e.kind == "clean":
                        if (duration != Q(case["cleaning_minutes"][stage - 1])
                                or e.lot is not None or e.product is not None or e.volume != 0):
                            violations.add("cleaning_duration_or_payload")
                        last_clean = e.end
                        cleaning[key] += 1
                        continue
                    if type(e.product) is not int or e.product not in products:
                        violations.add("unknown_product")
                        continue
                    if e.kind == "changeover":
                        if (e.product == configured or e.lot is not None or e.volume != 0
                                or duration != Q(case["setups"][stage - 1][configured][e.product])):
                            violations.add("changeover_duration_or_setup")
                        changeovers.setdefault(key, []).append((configured, e.product))
                        configured = e.product
                        continue
                    if e.product != configured:
                        violations.add("run_without_setup")
                    if last_clean is None or e.end - last_clean > hygiene:
                        violations.add("temporal_cleaning_elapsed")
                    allowed = case.get("eligible_pairs")
                    if allowed is not None and line not in allowed[e.product]:
                        violations.add("material_or_eligibility")
                    _, minimum, maximum, *_ = case["properties"][e.product]
                    expected = Q(case["prep_minutes"]) if stage == 1 else e.volume / Q(case["rates"][line - 1])
                    if not Q(minimum) <= e.volume <= Q(maximum):
                        violations.add("lot_bounds")
                    if duration != expected:
                        violations.add("run_duration")
                    if type(e.lot) is not str or not e.lot or stage in runs[e.lot]:
                        violations.add("duplicate_or_missing_lot")
                    else:
                        runs[e.lot][stage] = (e, last_clean)
                if strict and cleaning[key] - 1 > case["max_temporal_slots"][stage - 1][line - 1][week - 1]:
                    violations.add("temporal_slot_limit")
                if not any(event.kind == "run" for event in track):
                    violations.add("resource_without_production")
                endings[key] = previous_end
                configured_previous[stage, line] = configured

    balances, slots = defaultdict(Q), Counter()
    for pair in runs.values():
        if set(pair) != {1, 2}:
            violations.add("missing_stage")
            continue
        (prep, prep_clean), (fill, _) = pair[1], pair[2]
        if (prep.line, prep.week, prep.product, prep.volume) != (fill.line, fill.week, fill.product, fill.volume):
            violations.add("material_or_eligibility")
        if prep.end > fill.start:
            violations.add("filling_before_preparation")
        if prep_clean is None or fill.start - prep_clean > case["cleaning_limits_minutes"][0]:
            violations.add("tank_hygiene_during_hold")
        if any(e is not prep and e.start < fill.start and e.end > prep.end
               for e in tracks[1, prep.line, prep.week]):
            violations.add("tank_reused_before_transfer")
        slots[fill.product, fill.line, fill.week] += 1
        balances[fill.product, fill.week] += fill.volume
    if not runs:
        violations.add("missing_production_runs")
    if strict:
        for (p, line, week), count in slots.items():
            if count > case["max_slots"][line - 1][week - 1]:
                violations.add("lot_slot_limit")
        for line in lines:
            for week in weeks:
                if changeovers.get((1, line, week), []) != changeovers.get((2, line, week), []):
                    violations.add("stage_transition_disagreement")

    backlog_periods, terminal, ledger = 0, [], []
    holding_weight = backlog_weight = Q(0)
    for p, demands in enumerate(case["quantities"]):
        net = Q(0)
        factor, _, _, *weights = case["properties"][p]
        factor = Q(factor)
        for week, packs in enumerate(demands, start=1):
            produced = balances[p, week]
            net += produced - Q(packs) * factor
            stock, backlog = max(0, net) / factor, max(0, -net) / factor
            ledger.append({"product": p, "week": week, "demand_packs": str(packs),
                           "filled_liters": str(produced), "stock_packs": str(stock), "backlog_packs": str(backlog)})
            backlog_periods += net < 0
            if weights:
                holding_weight += stock * Q(weights[0])
                backlog_weight += backlog * Q(weights[1])
        terminal.append(net)
    if any(value < 0 for value in terminal):
        violations.add("terminal_backlog")
    score = {"holding": holding_weight, "backlog": backlog_weight}
    if strict:
        score["changeovers"] = sum(Q(case["change_weights"][i][j]) for key, pairs in changeovers.items()
                                   if key[0] == 1 for i, j in pairs)
        score["full_cleanings_including_opening"] = sum(cleaning.values()) * Q(case["clean_weight"])
    return {"state": "violated" if violations else "valid_in_declared_scope", "violations": sorted(violations),
            "backlog_product_weeks": backlog_periods, "terminal_net_liters": list(map(str, terminal)),
            "ledger": ledger, "objective_weights": {key: str(value) for key, value in score.items()},
            "resource_ends_min": {"/".join(map(str, key)): str(value) for key, value in endings.items()},
            "cleaning_counts": {"/".join(map(str, key)): value for key, value in cleaning.items()}}
