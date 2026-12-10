"""Regressions for industrial study membership, replay and the committed gate."""

from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from supply_optimizer.industrial import study, study_checkpoint, study_design
from supply_optimizer.prospective.checkpoint import digest, json_bytes, read_json, write_json
from supply_optimizer.prospective.environment import Episode, Event, GroundTruth
from supply_optimizer.prospective.policies import Settings
from supply_optimizer.prospective.state import Network, State


SETTINGS = Settings(horizon=1, method="naive", protection_quantile=.9)
INDEX = study.PILOT_INDICES[0]
CALLS = study.CALLS_PER_BLOCK


@pytest.fixture(autouse=True)
def small_episodes(monkeypatch):
    def episode(split, index, scenario, *, seed, weeks):
        network = Network(np.array([[1.], [1.]]), np.array([8., 8.]), np.array([[2.], [1.]]),
                          np.ones((2, 1)), np.array([.1]), np.array([10.]), np.array([[4.], [4.]]),
                          np.array([10.]), np.array([0]), np.ones((2, 1), bool), np.ones((2, 1), bool))
        demand = np.where(np.arange(weeks) % 2, 2., 5.)[None, None, :]
        events = (Event("capacity", 2, 2, 4, 0, 0.),) if scenario == "outage" else ()
        return Episode(network, State(np.zeros((1, 1)), np.zeros((2, 1), bool)),
                       np.tile([5., 2.], 24)[None, None, :], GroundTruth(demand, events))

    monkeypatch.setattr(study_checkpoint, "generate", episode)


def run(path, *, count=1, max_calls=CALLS, wall_seconds=180.):
    return study.run_blocks(path, split="pilot", count=count, settings=SETTINGS, max_calls=max_calls,
                            wall_seconds=wall_seconds)


@pytest.fixture
def saved(tmp_path):
    path = tmp_path / "study"
    result = run(path)
    assert result["solver_calls"] == CALLS
    return path


def fail_solve(*args, **kwargs):
    pytest.fail("resume or preflight attempted a solver dispatch")


def rewrite(path, mutate, mutate_plans=None):
    record_path, plan_path = study_checkpoint.paths(path, INDEX)
    record = read_json(record_path)
    block = record["block"]
    mutate(block)
    if mutate_plans is not None:
        with np.load(plan_path, allow_pickle=False) as archive:
            arrays = {name: archive[name] for name in archive.files}
        mutate_plans(arrays)
        np.savez_compressed(plan_path, **arrays)
        block["plans_sha256"] = study.file_hash(plan_path)
    record["checksum"] = digest(json_bytes(block))
    write_json(record_path, record)


def test_checkpoints_resume_without_calls_or_metric_changes(saved, monkeypatch):
    original = read_json(saved / "manifest.json")
    monkeypatch.setattr(study, "_block", fail_solve)
    assert study.verify_saved_block(saved, INDEX) == 14
    resumed = run(saved)
    assert resumed["status"] == "complete"
    assert resumed["reserved_calls"] == resumed["solver_calls"] == CALLS
    assert resumed["episode_csv_sha256"] == original["episode_csv_sha256"]
    assert resumed["block_checksums"] == original["block_checksums"]
    assert resumed["simultaneous_precision_met"] is False  # One realization has no interval.


@pytest.mark.parametrize(("mutate", "message"), (
    (lambda b: b["cells"].pop(), "14 scenario"),
    (lambda b: b["cells"].__setitem__(1, b["cells"][0]), "cell identity"),
    (lambda b: b["cells"][0]["identity"].update(variant="B1"), "cell identity"),
    (lambda b: b["cells"][0]["identity"].update(source_revision={"commit": "a" * 40}), "cell identity"),
    (lambda b: b["cells"][0]["identity"].update(realization_index=INDEX + 1), "cell identity"),
    (lambda b: b["cells"][0].update(forecasts_sha256="a" * 64), "forecast origins"),
    (lambda b: b["cells"][1]["identity"]["protection_configuration"].update(protection_quantile=None), "cell identity"),
    (lambda b: b["rows"].__setitem__(slice(None), b["rows"][:6]), "KPIs"),
    (lambda b: b["rows"].__setitem__(1, b["rows"][0]), "KPIs"),
    (lambda b: b["rows"][0].update(fill_rate=.25, lost_sales_units=-3, realized_operating_cost=12), "KPIs"),
    (lambda b: b["segments"][0].update(used_hours=True), "KPIs"),
    (lambda b: b["cells"][2]["trace"][0]["solver"].update(raw_status=False), "solver raw_status"),
    (lambda b: b["cells"][2]["trace"][0]["solver"].update(relative_gap=-1), "solver gap"),
    (lambda b: b["cells"][2]["trace"][0]["solver"].update(termination_reason="time_limit"), "solver"),
    (lambda b: b["cells"][2]["trace"][0]["solver"].update(primal_objective=1e9), "one-period primal"),
    (lambda b: b["cells"][6]["oracle"].update(physical_trajectory_verified=1), "oracle checkpoint"),
    (lambda b: b["cells"][6]["oracle"].update(numeric_lower=1e9), "oracle checkpoint"),
    (lambda b: b["cells"][6]["oracle"].update(incumbent_source="verified_A_witness_for_D"), "oracle witness"),
))
def test_rehashed_semantic_tampering_rejected_on_verify_and_resume(saved, monkeypatch, mutate, message):
    rewrite(saved, mutate)
    monkeypatch.setattr(study, "_block", fail_solve)
    with pytest.raises(ValueError, match=message):
        study.verify_saved_block(saved, INDEX)
    with pytest.raises(ValueError, match=message):
        run(saved)


@pytest.mark.parametrize(("transform", "message"), (
    (lambda a: a.update(unexpected=np.array([0.])), "NPZ members"),
    (lambda a: a.pop("normal_A0_activation"), "NPZ members"),
    (lambda a: a.update(normal_A0_activation=a["normal_A0_activation"].astype(int)), "shape or dtype"),
    (lambda a: a.update(normal_A0_shipment=a["normal_A0_shipment"][:-1]), "shape or dtype"),
    (lambda a: a.update(normal_A0_shipment=a["normal_A0_shipment"].astype(object)), "Object arrays"),
))
def test_npz_names_shapes_and_types_are_checked(saved, monkeypatch, transform, message):
    rewrite(saved, lambda b: None, transform)
    monkeypatch.setattr(study, "_block", fail_solve)
    with pytest.raises(ValueError, match=message):
        study.verify_saved_block(saved, INDEX)
    with pytest.raises(ValueError, match=message):
        run(saved)


def test_crossed_variants_rejected_even_after_rebinding_array_digests(saved, monkeypatch):
    def swap_cells(block):
        for scenario in study.SCENARIOS:
            cells = [c for c in block["cells"] if c["identity"]["scenario"] == scenario]
            cells[0]["actions_sha256"], cells[1]["actions_sha256"] = cells[1]["actions_sha256"], cells[0]["actions_sha256"]

    def swap_arrays(arrays):
        for scenario in study.SCENARIOS:
            for suffix in ("shipment", "activation"):
                a, b = f"{scenario}_A0_{suffix}", f"{scenario}_A1_{suffix}"
                arrays[a], arrays[b] = arrays[b], arrays[a]

    rewrite(saved, swap_cells, swap_arrays)
    monkeypatch.setattr(study, "_block", fail_solve)
    with pytest.raises(ValueError, match="heuristic or fallback"):
        run(saved)


def test_unavailable_oracle_is_explicit_and_primary_comparisons_survive(tmp_path, monkeypatch):
    real_oracle = study.run_oracle

    def unavailable(*args, **kwargs):
        result = real_oracle(*args, **kwargs)
        trace = [dict(result.trace[0])]
        trace[0]["solver"] = trace[0]["solver"] | {
            "status": "no_feasible_solution_found", "termination_reason": "time_limit", "primal_objective": None,
            "raw_status": 1, "native_status": None, "solver_message": "Time limit reached.",
            "primal_unavailable_reason": "test no admissible candidate", "dual_bound": None,
            "dual_unavailable_reason": "test no bound", "relative_gap": None, "absolute_gap": None,
        }
        return replace(result, outcomes=(), trace=tuple(trace), oracle=result.oracle | {
            "numeric_lower": None, "executed_cost": None, "physical_trajectory_verified": False,
            "primal_upper_bound": None, "verified_incumbent_cost": None, "incumbent_source": None,
            "upper_unavailable_reason": "test no candidate", "lower_unavailable_reason": "test no bound",
        })

    monkeypatch.setattr(study, "run_oracle", unavailable)
    result = run(tmp_path)
    assert result["status"] == "complete"
    assert result["solver_calls"] == CALLS
    assert study.verify_saved_block(tmp_path, INDEX) == 12
    with (tmp_path / "paired_statistics.csv").open() as stream:
        assert sum(",True," in row for row in stream) == 8


def test_interrupted_write_has_one_documented_retry_and_complete_resume(tmp_path, monkeypatch):
    real_block = study._block

    def interrupted(*args):
        _, path = study_checkpoint.paths(tmp_path, INDEX)
        path.write_bytes(b"interrupted artifact before block marker")
        raise OSError("interrupted after reservation")

    with monkeypatch.context() as scoped:
        scoped.setattr(study, "_block", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            run(tmp_path, max_calls=2 * CALLS)
    assert read_json(tmp_path / "progress.json")["reservations"] == [INDEX]
    monkeypatch.setattr(study, "_block", real_block)
    result = run(tmp_path, max_calls=2 * CALLS)
    assert result["status"] == "complete"
    assert result["reserved_calls"] == 2 * CALLS
    assert result["solver_calls"] == CALLS
    monkeypatch.setattr(study, "_block", fail_solve)
    assert run(tmp_path, max_calls=2 * CALLS)["reserved_calls"] == 2 * CALLS


def test_exhausted_reservation_never_claims_precision_or_retries(tmp_path, monkeypatch):
    def interrupted(*args):
        raise OSError("interrupted after reservation")

    with monkeypatch.context() as scoped:
        scoped.setattr(study, "_block", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            run(tmp_path)
    monkeypatch.setattr(study, "_block", fail_solve)
    exhausted = run(tmp_path)
    assert exhausted["status"] == "budget_exhausted"
    assert exhausted["completed_indices"] == []
    assert exhausted["simultaneous_precision_met"] is False
    assert exhausted["reserved_calls"] == CALLS and exhausted["solver_calls"] == 0


def test_one_completed_block_cannot_certify_a_two_block_design(tmp_path, monkeypatch):
    produce = study._block

    def interrupt_second(directory, protocol, signature, index, settings):
        if index != INDEX:
            raise OSError("second reservation interrupted")
        return produce(directory, protocol, signature, index, settings)

    monkeypatch.setattr(study, "_block", interrupt_second)
    with pytest.raises(OSError, match="second reservation"):
        run(tmp_path, count=2, max_calls=2 * CALLS)
    monkeypatch.setattr(study, "_block", fail_solve)
    partial = run(tmp_path, count=2, max_calls=2 * CALLS)
    assert partial["completed_indices"] == [INDEX]
    assert partial["status"] == "budget_exhausted"
    assert partial["simultaneous_precision_met"] is False
    assert partial["reserved_calls"] == 2 * CALLS and partial["solver_calls"] == CALLS
    assert study.verify_saved_block(tmp_path, INDEX) == 14


@pytest.mark.parametrize("reservations", ([True], [INDEX + 1], [INDEX, INDEX + 2], [INDEX, INDEX]))
def test_bad_reservation_ledger_fails_before_dispatch(saved, monkeypatch, reservations):
    path = saved / "progress.json"
    write_json(path, read_json(path) | {"reservations": reservations})
    monkeypatch.setattr(study, "_block", fail_solve)
    with pytest.raises(ValueError, match="reservation"):
        run(saved)


def test_unreserved_block_markers_are_rejected(saved, monkeypatch):
    shutil.copyfile(saved / f"block-{INDEX}.json", saved / f"block-{INDEX + 1}.json")
    monkeypatch.setattr(study, "_block", fail_solve)
    with pytest.raises(ValueError, match="unreserved"):
        run(saved)


def _protocol(source, commit):
    pilot = dict(indices=list(study.PILOT_INDICES), source_commit=commit, manifest_sha256="a" * 64,
                 episode_sha256="b" * 64, block_checksums=[f"{i:064x}" for i in range(12)],
                 block_seconds=[1.] * 12, paired_differences=[[0.] * 12 for _ in study.ENDPOINTS])
    return study_design.make_protocol(SETTINGS, pilot, source, 26_000, 21_600)


@pytest.mark.parametrize(("field", "replacement"), (
    ("version", 999), ("holdout_split", "development"), ("workers", 9), ("weeks", 99), ("variants", ["A0"]),
    ("planned_calls", 0), ("root_seed", True), ("target_width_met_in_plan", 1), ("holdout_indices", [100]),
    ("max_calls", 1), ("wall_seconds", 5), ("source_digest", "b" * 64), ("precision", []),
    ("primary_cost_units", "USD"), ("scenarios", ["normal"]),
))
def test_committed_but_inconsistent_protocol_does_not_dispatch(tmp_path, monkeypatch, field, replacement):
    root = Path(study_design.__file__).resolve().parents[3]
    protocol_path = root / "runs" / "008-b1" / "test-frozen.json"
    protocol_path.parent.mkdir(parents=True, exist_ok=True)
    original = _protocol(study_design.evidence_source(), "a" * 40)
    data = original | {field: replacement}
    write_json(protocol_path, data)
    monkeypatch.setattr(study_design, "source_revision", lambda: {"dirty": False})
    monkeypatch.setattr(study_design, "git", lambda *args, **kwargs: json_bytes(data))
    monkeypatch.setattr(study, "_execute", fail_solve)
    try:
        with pytest.raises(ValueError):
            study.confirm(protocol_path, tmp_path / "not-created")
        assert not (tmp_path / "not-created").exists()
    finally:
        protocol_path.unlink()


def test_git_commit_binds_protocol_bytes_and_pilot_source(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(("git", "-C", str(repo), *args), text=True).strip()

    git("init", "-q")
    git("config", "user.name", "Study Fixture")
    git("config", "user.email", "study-fixture@example.invalid")
    src = repo / "src" / "supply_optimizer" / "industrial" / "study_design.py"
    src.parent.mkdir(parents=True)
    src.write_text("source for git-tree fixture", encoding="utf-8")
    git("add", "src")
    git("commit", "-qm", "Test pilot source")
    pilot_sha = git("rev-parse", "HEAD")
    source = "c" * 64
    data = _protocol(source, pilot_sha)
    path = repo / "frozen.json"
    write_json(path, data)
    monkeypatch.setattr(study_design, "__file__", str(src))
    monkeypatch.setattr(study_design, "source_revision", lambda: {"dirty": False})
    monkeypatch.setattr(study_design, "evidence_source", lambda: source)
    monkeypatch.setattr(study, "_execute", lambda out, design: design)

    with pytest.raises(ValueError, match="committed"):
        study.confirm(path, repo / "out")
    git("add", "frozen.json")
    git("commit", "-qm", "Freeze test protocol")
    design = study.confirm(path, repo / "out")
    assert design.indices == tuple(data["holdout_indices"]) and design.max_calls == 26_000
    assert design.frozen_sha256 == digest(json_bytes(data)) and design.split == "heldout"

    write_json(path, data | {"workers": 9})
    with pytest.raises(ValueError, match="committed bytes"):
        study.confirm(path, repo / "out")
    write_json(path, data)
    src.write_text("changed study source", encoding="utf-8")
    git("add", "src")
    git("commit", "-qm", "Change study source after pilot")
    with pytest.raises(ValueError, match="pilot revision"):
        study.confirm(path, repo / "out")


def test_primary_series_rejects_missing_duplicates_and_nonfinite():
    values = [
        dict(scenario=s, contrast=c, metric=m, index=i, difference=0.) for s, c, m in study.ENDPOINTS
        for i in (300, 301)
    ]
    assert len(study._primary_values(pd.DataFrame(values), (300, 301))) == 8
    with pytest.raises(ValueError, match="finite paired"):
        study._primary_values(pd.DataFrame(values[:-1]), (300, 301))
    with pytest.raises(ValueError, match="finite paired"):
        study._primary_values(pd.DataFrame(values + values[-1:]), (300, 301))
    values[-1]["difference"] = float("inf")
    with pytest.raises(ValueError, match="finite paired"):
        study._primary_values(pd.DataFrame(values), (300, 301))


def test_legacy_historical_protocol_cannot_dispatch(tmp_path, monkeypatch):
    path = Path("docs/benchmarks/round-006-b2/frozen-confirmatory.json")
    monkeypatch.setattr(study_design, "source_revision", lambda: {"dirty": False})
    monkeypatch.setattr(study, "_execute", fail_solve)
    with pytest.raises(ValueError, match="unsupported frozen study version"):
        study.confirm(path, tmp_path)
    with pytest.raises(ValueError, match="pilot indices only"):
        study.run_blocks(tmp_path, split="heldout", count=1, settings=SETTINGS, max_calls=CALLS, wall_seconds=180.)


def test_confirmation_cli_exits_nonzero_for_partial_study(monkeypatch, capsys):
    from supply_optimizer.industrial.__main__ import main

    monkeypatch.setattr(sys, "argv", ["industrial", "confirm", "frozen.json", "out"])
    monkeypatch.setattr(study, "confirm", lambda *_: {"status": "budget_exhausted"})
    assert main() == 3
    assert capsys.readouterr().out.strip() == "budget_exhausted"
