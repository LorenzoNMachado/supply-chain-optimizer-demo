
from dataclasses import replace
from datetime import datetime, timedelta
from io import BytesIO
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pytest

from supply_optimizer.industrial.backtest import forecast_summary, rolling_backtest
from supply_optimizer.industrial.retail import HEADER, MEMBER, RetailDesign, SHEETS, build_panel, historical_episode, rows_from_archive
from supply_optimizer.industrial.study import freeze
from supply_optimizer.industrial.trigeiro import ClstCase, solve, verify
from supply_optimizer.prospective.checkpoint import write_json
from supply_optimizer.prospective.environment import Episode, Event, GroundTruth
from supply_optimizer.prospective.evaluation import Experiment, run_experiment
from supply_optimizer.prospective.forecasting import planning_resolution, point_forecast
from supply_optimizer.prospective.policies import Settings
from supply_optimizer.prospective.simulation import run_episode
from supply_optimizer.prospective.state import Network, State
from supply_optimizer.prospective.validation import certify_ledger


def retail_fixture():
    design = RetailDesign(start="2011-01-03", train=40, validation=8, test=8, skus=1, markets=2,
                          min_main_weeks=2, min_other_weeks=2)
    start = datetime.fromisoformat(design.start)
    rows = [
        (SHEETS[1], "123456", "12345", 1 + (week % 3), start + timedelta(weeks=week), market)
        for week in range(design.weeks) if week != 7 for market in ("UK", "NL")
    ]
    return design, rows


def test_retail_selection_training_only_and_source_masks():
    design, rows = retail_fixture()
    final = rows[-1][4]
    data = build_panel(rows + [
        (SHEETS[1], "C12345", "12345", -100, final, "UK"),
        (SHEETS[1], "123456", "77777", 100_000, final, "future market"),
        (SHEETS[1], "123456", "99999", 300_000, final, "UK"),
    ], design)
    assert data.manifest["skus"] == ["12345"]
    assert data.manifest["markets"] == ["NL", "UK"]
    assert data.manifest["counts"]["return_units"] == 100
    assert not data.observed[..., 7].any()
    assert not data.availability_known.any()
    changed = build_panel(rows + [(SHEETS[1], "111111", "12345", 1_000, final, "UK")], design)
    a, b = (historical_episode(panel, "test") for panel in (data, changed))
    np.testing.assert_array_equal(a.network.capacity, b.network.capacity)
    np.testing.assert_array_equal(a.warmup, b.warmup)
    assert np.all(a.warmup[..., 7] == a.warmup[..., 6])


def test_retail_blocks_missing_settlement_week_but_not_missing_history():
    design, rows = retail_fixture()
    last_week = rows[-1][4]
    data = build_panel([row for row in rows if row[4] != last_week], design)
    with pytest.raises(ValueError, match="coverage in the scored interval"):
        historical_episode(data, "test")


def test_backtest_holds_common_origins_and_released_errors():
    design, rows = retail_fixture()
    example = build_panel(rows, design)
    config = Settings(method="exponential_smoothing", alpha=.5)
    begin = design.train + design.validation
    ledger = rolling_backtest(example, config, begin, design.weeks, horizon=3)
    assert (ledger["training_cutoff"] < ledger["origin"]).all()
    assert (ledger["target"] >= ledger["origin"]).all()
    assert ledger["q95"].notna().all()
    assert (ledger["q50"] <= ledger["q75"]).all() and (ledger["q90"] <= ledger["q95"]).all()
    assert set(forecast_summary(ledger).lead) == {1, 2, 3}
    assert (forecast_summary(ledger)["mase_count"] > 0).all()
    modified = example.values.copy()
    modified[..., begin:] += 50
    twin = replace(example, values=modified)
    second = rolling_backtest(twin, config, begin, design.weeks, horizon=3)
    columns = ["market", "sku", "lead", "point", "q50", "q75", "q90", "q95"]
    pd.testing.assert_frame_equal(ledger[ledger.origin == ledger.origin.min()][columns],
                                  second[second.origin == second.origin.min()][columns])


def test_simple_exponential_smoothing_recurrence():
    history = np.array([1., 3., 6.])[None, None, :]
    result = point_forecast(history, 2, "exponential_smoothing", alpha=.5)
    np.testing.assert_array_equal(result, np.array([4., 4.])[None, None, :])
    np.testing.assert_array_equal(planning_resolution(np.array([0., 1e-7, 1e-5])), [0., 0., 1e-5])


def test_synthetic_workbook_schema_discards_customer_id(tmp_path):
    Workbook = pytest.importorskip("openpyxl").Workbook

    workbook = Workbook()
    workbook.active.title = SHEETS[0]
    workbook.create_sheet(SHEETS[1])
    start = datetime(2011, 1, 3)
    for sheet in workbook:
        sheet.append(HEADER)
        sheet.append(("123456", "90811", "name", 3, start, .15, 12345, "UK"))
    stream = BytesIO()
    workbook.save(stream)
    archive = tmp_path / "fixture.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr(MEMBER, stream.getvalue())
    values, checksum = rows_from_archive(archive)
    assert list(values) == [(sheet, "123456", "90811", 3, start, "UK") for sheet in SHEETS]
    assert len(checksum) == 64


def protection_fixture(storage=6., events=()):
    network = Network(np.array([[1.]]), np.array([6.]), np.array([[2.]]), np.array([[1.]]),
                      np.array([1.]), np.array([10.]), np.array([[4.]]), np.array([storage]),
                      np.array([0]), np.ones((1, 1), bool), np.ones((1, 1), bool))
    return Episode(network, State(np.zeros((1, 1)), np.zeros((1, 1), bool)),
                   np.tile([5., 2.], 24)[None, None, :], GroundTruth(np.array([2., 2.])[None, None, :], events))


@pytest.mark.parametrize("policy", ("A", "B", "C"))
def test_shared_soft_safety_target_is_inventory_not_consumption(policy):
    episode = protection_fixture()
    settings = Settings(method="naive", horizon=1, protection_quantile=.90)
    result = run_episode(episode, policy, settings)
    assert result.forecasts[0].values.item() == 2
    assert result.forecasts[0].safety_stock.item() == 2
    assert result.forecasts[1].safety_stock.item() == 0
    assert result.outcomes[0].served.item() == 2
    assert result.outcomes[0].closing.stock.item() == 2
    assert certify_ledger(episode, result.outcomes, fixed=policy != "C") == 18
    before = run_episode(episode, policy, replace(settings, protection_quantile=None))
    assert before.outcomes[0].closing.stock.item() == 0


@pytest.mark.parametrize("storage,events", [(0., ()), (2., ()), (6., (Event("capacity", 0, 0, 1, 0, 0.),))])
def test_soft_targets_keep_a_saturated_or_interrupted_plan_feasible(storage, events):
    episode = protection_fixture(storage, events)
    settings = Settings(method="naive", horizon=1, protection_quantile=.90)
    for name in ("A", "B", "C"):
        result = run_episode(episode, name, settings)
        assert result.forecasts[0].safety_stock.item() == 2
        assert result.outcomes[0].closing.stock.item() == 0
        assert sum(row.costs[-1] for row in result.outcomes) == (40 if storage == 0 else 20 if events else 0)
        certify_ledger(episode, result.outcomes, fixed=name != "C")


def test_protection_preserves_issued_values_before_divergent_reveals():
    episode = protection_fixture()
    twin = replace(episode, truth=GroundTruth(np.array([20., 22.])[None, None, :], ()))
    config = Settings(method="naive", horizon=1, protection_quantile=.90)
    for name in ("A", "B", "C"):
        base, changed = (run_episode(ep, name, config) for ep in (episode, twin))
        np.testing.assert_array_equal(base.forecasts[0].safety_stock, changed.forecasts[0].safety_stock)
        np.testing.assert_array_equal(base.outcomes[0].action.shipments, changed.outcomes[0].action.shipments)


def test_independent_lot_size_requires_setup_each_period_and_reconciles():
    case = ClstCase(np.array([[2., 2., 2.]]), np.array([6., 3., 3.]),
                    np.array([1.]), np.array([10.]), np.array([1.]))
    record = solve(case, 10.)
    assert record["verified_cost"] == 22
    with pytest.raises(ValueError, match="requires a new setup"):
        verify(case, np.array([[2, 2, 2]]), np.array([[True, False, True]]))
    with pytest.raises(ValueError, match="including setup time"):
        verify(case, np.array([[6, 0, 0]]), np.array([[True, False, False]]))


def test_precision_freezes_reserved_indices_and_call_count(tmp_path, monkeypatch):
    from supply_optimizer.industrial import study

    pilot = tmp_path / "pilot"
    pilot.mkdir()
    settings = Settings(horizon=1, protection_quantile=.90)
    monkeypatch.setattr(study, "evidence_source", lambda: "f" * 64)
    monkeypatch.setattr(study, "source_revision", lambda: {"commit": "a" * 40, "dirty": False})
    monkeypatch.setattr(study, "validate_pilot_revision", lambda *_: None)
    rows = [
        dict(index=index, scenario=scenario, variant=variant, total_realized_modeled_cost=2e6+50*index,
             realized_operating_cost=1.9e6+50*index, lost_sales_penalty=1e5, lost_sales_units=100,
             fill_rate=.96)
        for index in study.PILOT_INDICES for scenario in study.SCENARIOS for variant in ("A1", "B1", "C1")
    ]
    checksums = [f"{index:064x}" for index in study.PILOT_INDICES]

    def verified_block(_, protocol, signature, index, settings):
        return {"rows": [row for row in rows if row["index"] == index], "seconds": 1.,
                "checksum": f"{index:064x}", "solver_calls": study.CALLS_PER_BLOCK}

    monkeypatch.setattr(study, "read_block", verified_block)
    design = study.Design("pilot", study.PILOT_INDICES, settings, 12 * study.CALLS_PER_BLOCK, 7200)
    protocol = study._protocol(design)
    signature = study.digest(study.json_bytes(protocol))
    for index in study.PILOT_INDICES:
        write_json(pilot / f"block-{index}.json", {})
    write_json(pilot / "progress.json", {
        "schema_version": study.SCHEMA, "signature": signature, "reservations": study.PILOT_INDICES,
        "elapsed_seconds": 12., "pending": None,
    })
    data = pilot / "episodes.csv"
    table = pd.DataFrame(rows)
    table.reindex(sorted(table.columns), axis="columns").to_csv(data, index=False, lineterminator="\n")
    write_json(pilot / "manifest.json", protocol | {
        "status": "complete", "signature": signature, "completed_indices": study.PILOT_INDICES,
        "episode_csv_sha256": study.file_hash(data), "block_seconds": [1.] * 12,
        "block_checksums": checksums, "reserved_calls": 12 * study.CALLS_PER_BLOCK,
        "solver_calls": 12 * study.CALLS_PER_BLOCK,
    })
    path = tmp_path / "freeze.json"
    record = freeze(pilot, path)
    assert len(record["precision"]) == 8
    assert record["holdout_indices"] == list(range(300, 364))
    assert record["pilot"]["indices"] == list(study.PILOT_INDICES)
    assert record["planned_calls"] == 64 * 194
    with pytest.raises(ValueError, match="may not be overwritten"):
        freeze(pilot, path)


def test_protected_checkpoint_reconstructs_forecast_and_stock_target(tmp_path):
    spec = Experiment("episode", "development", Settings(protection_quantile=.90, horizon=1),
                      1, 60., 5, weeks=2)
    first = run_experiment(spec, tmp_path)
    replay = run_experiment(spec, tmp_path, resume=True)
    assert first["checked_episodes"] == replay["checked_episodes"] == 4
    assert first["reserved_solver_calls"] == replay["reserved_solver_calls"] == 5
