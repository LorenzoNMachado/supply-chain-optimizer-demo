"""Regression cases for the 009-A evidence integrity audit."""

from copy import deepcopy
import csv
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from scripts import executive_bundle as bundle
from supply_optimizer.industrial import flexibility as flex
from supply_optimizer.prospective.checkpoint import digest, json_bytes
from supply_optimizer.prospective.environment import generate
from supply_optimizer.prospective.information import decision_view
from supply_optimizer.prospective.settlement import settle
from supply_optimizer.prospective.simulation import EpisodeResult
from supply_optimizer.prospective.state import Action


ARCHIVE = Path("docs/benchmarks/round-008-b2/executive")


def _trajectory(episode, policy, settings, *, optimizer):
    """Provide one unit on the standby route at release and no other shipments."""
    p, d, k = episode.network.shape
    state, history = episode.initial, episode.warmup
    outcomes = []
    trace = []
    for week in range(flex.WEEKS):
        x, active = np.zeros((p, d, k)), np.zeros((p, k), bool)
        if policy == "C" and episode.network.lanes[1, 0] and week == flex.OUTAGE_START:
            x[1, 0, 0], active[1, 0] = 1., True
        demand = episode.truth.demand[..., week]
        outcome = settle(decision_view(episode, state, history, week, 1), Action(x, active), demand)
        state = outcome.closing
        outcomes.append(outcome)
        history = np.concatenate((history, demand[..., None]), axis=-1)
        trace.append({"solver": {"relative_gap": None, "termination_reason": "time_limit", "execution_seconds": 0.,
                                 "dual_bound": None}, "total_seconds": 0., "build_seconds": 0., "validation_seconds": 0.})
    return EpisodeResult(policy, tuple(outcomes), (), tuple(trace))


@pytest.fixture(scope="module")
def evidence():
    base = generate("development", 300, "normal", weeks=flex.WEEKS)
    case = next(item for item in flex.CASES if item.name == "long_reserve")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(flex, "run_episode", _trajectory)
        block = json.loads(json_bytes(flex._block(300, (case,), base)))
    identity = {"signature": "fixture", "input_digest": "generated", "index": 300}
    return block, identity, case, base


def envelope(block, identity):
    material = {"block": block, "identity": identity}
    return material | {"sha256": digest(json_bytes(material))}


def test_complete_checkpoint_from_generated_actions(evidence):
    block, identity, case, base = evidence
    assert flex._valid_block(envelope(block, identity), identity, (case,), 48, base) == block


def _bad_reserve(block):
    row = block["episodes"][1]
    row["used_reserve_hours"] = row["released_reserve_hours"] + 10_000


def _negative_lane(block):
    lane = next(item for item in block["segments"] if item["axis"] == "lane")
    lane["shipments"] = -8_000_000.


def _move_outside_release(block):
    rows = block["route_windows"]
    inbound = next(item for item in rows if item["shipments"] == 1.)
    prior = next(item for item in rows if item["lane"] == inbound["lane"] and item["week"] == 1)
    inbound["shipments"], prior["shipments"] = 0., 1.


@pytest.mark.parametrize(("change", "message"), (
    (_bad_reserve, "used reserve"),
    (_negative_lane, "lane shipments"),
    (_move_outside_release, "outside its availability"),
    (lambda block: block["episodes"].append(block["episodes"][0]), "duplicating"),
    (lambda block: block["segments"].pop(), "segment identities"),
    (lambda block: block["route_windows"].pop(), "weekly route cells"),
    (lambda block: block["episodes"][0].update(weeks_with_outcomes=True), "invalid numeric"),
    (lambda block: block["episodes"][0].update(used_hours=-1.), "invalid numeric"),
))
def test_rehashed_invalid_checkpoint_is_rejected(evidence, change, message):
    original, identity, case, base = evidence
    block = deepcopy(original)
    change(block)
    block["pairs"] = [flex.cost_pair(*block["episodes"][:2], case, 300)]
    with pytest.raises(ValueError, match=message):
        flex._valid_block(envelope(block, identity), identity, (case,), 48, base)


def _reseal(root, name, change):
    path = root / name
    with path.open(newline="", encoding="utf-8") as source:
        reader = csv.DictReader(source)
        fields, rows = reader.fieldnames, list(reader)
    change(rows)
    with path.open("w", newline="", encoding="utf-8") as destination:
        writer = csv.DictWriter(destination, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    location = root / "manifest.json"
    manifest = bundle.json_file(location)
    manifest["assets"][name] = manifest["study"]["assets"][name] = bundle.checksum(path)
    manifest["study_manifest_sha256"] = digest(json_bytes(manifest["study"]))
    location.write_bytes(json_bytes(manifest))


@pytest.mark.parametrize(("asset", "change", "message"), (
    ("incremental.csv", lambda rows: rows[0].update(net_value="1000000000", incremental_commitment_ceiling="50000"),
     "incremental net_value"),
    ("incremental.csv", lambda rows: rows.pop(), "incremental comparison identities"),
    ("incremental.csv", lambda rows: rows[0].update(base="long_full"), "incremental comparison roles"),
    ("segments.csv", lambda rows: next(row for row in rows if row["axis"] == "lane").update(shipments="-8000000"),
     "lane shipments"),
    ("pairs.csv", lambda rows: rows[0].update(qualification_per_lane_ceiling="90000000"), "qualification_per_lane_ceiling"),
    ("pairs.csv", lambda rows: rows[0].update(premium_per_unit_ceiling="90000000"), "premium_per_unit_ceiling"),
    ("episodes.csv", lambda rows: next(row for row in rows if row["case"] == "long_reserve" and row["policy"] == "flexible")
     .update(committed_hours="1", released_reserve_hours="1", used_reserve_hours="99999"), "used reserve"),
))
def test_rehashed_invalid_bundle_is_rejected(tmp_path, asset, change, message):
    copy = tmp_path / "archive"
    shutil.copytree(ARCHIVE, copy)
    _reseal(copy, asset, change)
    with pytest.raises(ValueError, match=message):
        bundle.verify(copy)


def test_legacy_digest_is_anchored_outside_the_archive(tmp_path):
    copy = tmp_path / "archive"
    shutil.copytree(ARCHIVE, copy)
    location = copy / "manifest.json"
    metadata = bundle.json_file(location)
    metadata["archived_context"]["oracle"] = "Untrusted edit"
    location.write_bytes(json_bytes(metadata))
    with pytest.raises(ValueError, match="pinned audited archive"):
        bundle.verify(copy)


def test_standby_comparators_and_estimands_have_distinct_denominators():
    contract = bundle.standby_break_even(ARCHIVE)
    assert bundle.json_file(Path("docs/benchmarks/round-010-b1/standby-break-even.json")) == contract
    results = contract["comparisons"]
    incremental = results["incremental_reserve"]
    combined = results["combined_routes_and_reserve"]
    assert incremental["baseline"] == {"case": "long_callable", "policy": "flexible"}
    assert combined["baseline"] == {"case": "long_reserve", "policy": "fixed"}
    assert incremental["mean_of_ratios_brl_per_hour"] == pytest.approx(44.32075839875)
    assert incremental["ratio_of_totals_brl_per_hour"] == pytest.approx(44.37421806722)
    assert combined["mean_of_ratios_brl_per_hour"] == pytest.approx(148.92877177224)
    assert all(0. <= row["used_hours"] <= row["released_hours"] <= row["committed_hours"]
               for result in results.values() for row in result["blocks"])


def test_actual_resume_checks_saved_ledger_before_any_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(flex, "run_episode", _trajectory)
    expected = flex.run(tmp_path, count=1, max_calls=456)
    assert expected["status"] == "complete"

    def no_dispatch(*args, **kwargs):
        pytest.fail("resume attempted to regenerate a saved block")

    monkeypatch.setattr(flex, "_block", no_dispatch)
    assert flex.run(tmp_path, count=1, max_calls=456)["assets"] == expected["assets"]
    path = tmp_path / "block-300.json"
    record = json.loads(path.read_bytes())
    block = record["block"]
    _negative_lane(block)
    reserve = next(item for item in block["episodes"] if item["case"] == "long_reserve" and item["policy"] == "flexible")
    reserve["used_reserve_hours"] = reserve["released_reserve_hours"] + 10_000
    episodes = {(row["case"], row["policy"]): row for row in block["episodes"]}
    block["pairs"] = [flex.cost_pair(episodes[case.name, "fixed"], episodes[case.name, "flexible"], case, 300)
                      for case in flex.CASES]
    path.write_bytes(json_bytes(envelope(block, record["identity"])))
    with pytest.raises(ValueError, match="lane shipments|used reserve"):
        flex.run(tmp_path, count=1, max_calls=456)


def test_build_republishes_exact_validated_archive_bytes(tmp_path):
    manifest = bundle.json_file(ARCHIVE / "manifest.json")
    root = tmp_path / "study"
    root.mkdir()
    (root / "manifest.json").write_bytes(json_bytes(manifest["study"]))
    for name in bundle.ASSETS:
        shutil.copyfile(ARCHIVE / name, root / name)
    stamped = tmp_path / "sealed"
    assert bundle.build(root, ARCHIVE, stamped) == manifest["coverage"]
    assert bundle.checksum(stamped / "manifest.json") == bundle.AUDITED_ARCHIVE
