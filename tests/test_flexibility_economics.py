"""Checks for data lineage, protection masks and paired option accounting."""

from dataclasses import replace

import numpy as np
import pytest

from supply_optimizer.industrial import flexibility as flex, retail
from supply_optimizer.prospective.checkpoint import write_json
from supply_optimizer.prospective.environment import generate
from supply_optimizer.prospective.policies import Settings
from supply_optimizer.prospective.protection import safety_target
from supply_optimizer.prospective.simulation import run_episode


def saved_panel(tmp_path):
    design = retail.RetailDesign(train=2, validation=1, test=1, markets=2, skus=1)
    shape = (2, 1, 4)
    arrays = {"values": np.ones(shape), "observed": np.ones(shape, bool),
              "availability_known": np.zeros(shape, bool)}
    source = dict(author="Daqing Chen", license="CC BY 4.0", member=retail.MEMBER, member_sha256="a" * 64,
                  archive_url=retail.RETAIL_URL, archive_sha256=retail.RETAIL_SHA)
    manifest = {"schema_version": 2, "design": vars(design), "markets": ["UK", "Netherlands"], "skus": ["21212"],
                "week_start": ["2009-12-07", "2009-12-14", "2009-12-21", "2009-12-28"],
                "observed_days_per_week": [5] * 4, "selected_panel_units_by_split": [4., 2., 2.], "source": source}
    manifest["panel_sha256"] = retail.panel_digest(manifest, arrays)
    np.savez_compressed(tmp_path / "panel.npz", **arrays)
    write_json(tmp_path / "lineage.json", manifest)
    return manifest, arrays


@pytest.mark.parametrize("key", ["markets", "week_start", "skus", "source", "design"])
def test_lineage_check_binds_all_positional_axes_and_source(tmp_path, key):
    manifest, _ = saved_panel(tmp_path)
    assert retail.load_panel(tmp_path).values.shape == (2, 1, 4)
    if key == "source":
        manifest[key]["archive_sha256"] = "b" * 64
    elif key == "design":
        manifest[key].update(train=1, validation=2)
    else:
        manifest[key] = list(reversed(manifest[key])) if key != "skus" else ["12345"]
    write_json(tmp_path / "lineage.json", manifest)
    with pytest.raises(ValueError, match="checksum"):
        retail.load_panel(tmp_path)


def test_panel_structural_validation_detects_rehashed_bad_dates_and_unknown_masks(tmp_path):
    manifest, arrays = saved_panel(tmp_path)
    manifest["week_start"].reverse()
    manifest["panel_sha256"] = retail.panel_digest(manifest, arrays)
    write_json(tmp_path / "lineage.json", manifest)
    with pytest.raises(ValueError, match="positional"):
        retail.load_panel(tmp_path)
    manifest["week_start"].reverse()
    arrays["availability_known"][0, 0, 0] = True
    manifest["panel_sha256"] = retail.panel_digest(manifest, arrays)
    write_json(tmp_path / "lineage.json", manifest)
    np.savez_compressed(tmp_path / "panel.npz", **arrays)
    with pytest.raises(ValueError, match="masks"):
        retail.load_panel(tmp_path)


def test_safety_residuals_treat_observed_zero_as_data_and_exclude_missing_targets():
    settings = Settings(method="naive", protection_quantile=.90)
    history = np.tile([0., 10.], 24)[None, None, :]
    observed = np.ones(history.shape, bool)
    observed[..., 0::2] = False
    assert safety_target(history, 2, settings, observed=observed).item() == 0  # Fewer than 30 actuals.
    assert safety_target(history, 2, settings).item() == 10
    assert safety_target(history, 2, settings, observed=np.ones(history.shape, bool)).item() == 10
    assert safety_target(history, 2, settings, observed=np.zeros(history.shape, bool)).item() == 0


def test_option_fees_charge_commitments_and_only_activity_pays_premium():
    base = generate("development", 29, "normal", weeks=12, products=1)
    case = flex.Case("fixture", 1., 2, "single", callable_only=True, qualification=100., premium=3.,
                     reserve_fraction=.25, reserve_price=2.)
    candidate, enabled, reserve = flex.configure(base, case, flexible=True)
    result = run_episode(candidate, "C", flex.SETTINGS,
                         optimizer=flex._option_optimizer(case, base.network.capacity[flex.OUTAGE_PLANT]))
    values = flex.option_ledger(base, candidate, result.outcomes, enabled, reserve, case, flexible=True)
    assert values["qualification_cost"] == 100
    assert values["reserve_cost"] == pytest.approx(2 * reserve * len(result.outcomes))
    assert values["premium_cost"] == pytest.approx(3 * values["alternate_units"])
    assert values["used_reserve_hours"] <= values["released_reserve_hours"]
    assert all(not item.action.shipments[enabled].any() for item in result.outcomes[:flex.OUTAGE_START])
    assert all(not item.action.shipments[enabled].any() for item in result.outcomes[flex.OUTAGE_START+2:])


def test_unused_alternate_and_reserve_have_fees_but_no_traffic_and_no_per_unit_threshold():
    base = generate("development", 29, "normal", weeks=2, products=1)
    case = flex.Case("unused", 0., 2, "single", callable_only=True, qualification=17., premium=3.,
                     reserve_fraction=.25, reserve_price=2.)
    fixed, flexible = [], []
    for value, rows in ((False, fixed), (True, flexible)):
        episode, enabled, reserve = flex.configure(base, case, flexible=value)
        result = run_episode(episode, "C" if value else "B", flex.SETTINGS,
                             optimizer=flex._option_optimizer(case, base.network.capacity[flex.OUTAGE_PLANT]))
        rows.append(flex.episode_metrics(result) | flex.option_ledger(
            base, episode, result.outcomes, enabled, reserve, case, flexible=value))
    a, b = fixed[0], flexible[0]
    assert b["alternate_units"] == b["premium_cost"] == b["used_reserve_hours"] == 0
    assert b["qualification_cost"] == 17 and b["reserve_cost"] > 0
    pair = flex.cost_pair(a, b, case, 29)
    assert pair["premium_per_unit_ceiling"] is None
    assert pair["net_option_value"] == pytest.approx(-17 - b["reserve_cost"])


def test_callable_actions_are_invariant_to_later_unannounced_closure():
    base = generate("development", 22, "normal", weeks=12, products=1)
    case = flex.Case("future", 1., 2, "coverage", callable_only=True, reserve_fraction=.25)
    observed = []
    for exposure in (case, replace(case, loss=0.)):
        episode, _, _ = flex.configure(base, exposure, flexible=True)
        observed.append(run_episode(episode, "C", flex.SETTINGS,
                                    optimizer=flex._option_optimizer(case, base.network.capacity[flex.OUTAGE_PLANT])))
    for left, right in zip(observed[0].outcomes[:flex.OUTAGE_START], observed[1].outcomes, strict=False):
        np.testing.assert_array_equal(left.action.shipments, right.action.shipments)
        np.testing.assert_array_equal(left.action.activate, right.action.activate)
