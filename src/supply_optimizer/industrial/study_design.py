"""Versioned execution design and committed holdout gate for industrial studies."""

from dataclasses import asdict, dataclass
from math import floor, isclose, isfinite, sqrt
from pathlib import Path
import re
import subprocess

import numpy as np
from scipy.stats import chi2, t as student_t

from ..artifacts import source_revision
from ..prospective.checkpoint import digest, json_bytes, read_json
from ..prospective.environment import ROOT_SEED
from ..prospective.policies import Settings


SCHEMA = 2
SCENARIOS = ("normal", "outage")
VARIANTS = ("A0", "A1", "B0", "B1", "C0", "C1")
CELLS = tuple((scenario, variant) for scenario in SCENARIOS for variant in (*VARIANTS, "D"))
PRIMARY = ("B1-A1", "C1-B1")
METRICS = ("total_realized_modeled_cost", "fill_rate")
TARGET_WIDTH = dict(zip(METRICS, (25_000., .005), strict=True))
ENDPOINTS = tuple((s, c, m) for s in SCENARIOS for c in PRIMARY for m in sorted(METRICS))
WEEKS = 24
ORACLE_LIMIT = .50
CALLS_PER_BLOCK = len(SCENARIOS) * (4 * WEEKS + 1)
# Pilot index 300 was used for full-size engineering smoke checks in 008-B.1.
PILOT_INDICES = tuple(range(400, 412))
HOLDOUT_START = 300
MAX_BLOCKS, MAX_CALLS, MAX_SECONDS = 128, 26_000, 21_600
PRECISION_METHOD = "one-sided 80% upper SD; Bonferroni paired t critical value for eight endpoints"


def integer(value, minimum=0, maximum=None):
    return type(value) is int and value >= minimum and (maximum is None or value <= maximum)


def number(value, minimum=0):
    if type(value) is int:
        return -2**53 <= value <= 2**53 and value >= minimum
    return type(value) is float and isfinite(value) and value >= minimum


def checksum(value, length=64):
    return isinstance(value, str) and re.fullmatch(f"[0-9a-f]{{{length}}}", value) is not None


def object_fields(value, *fields):
    return isinstance(value, dict) and value.keys() == set(fields)


def evidence_source():
    root = Path(__file__).resolve().parents[1]
    files = sorted(root.rglob("*.py"), key=lambda path: path.relative_to(root).as_posix())
    return digest(b"\0".join(path.relative_to(root).as_posix().encode() + b"\0"
                            + path.read_bytes().replace(b"\r\n", b"\n") for path in files))


def parse_settings(data):
    if not object_fields(data, *asdict(Settings())):
        raise ValueError("unexpected study settings fields")
    for key, value in data.items():
        if key == "method":
            valid = type(value) is str
        elif key in ("horizon", "lookback", "season_length"):
            valid = integer(value, 1)
        else:
            valid = (key == "protection_quantile" and value is None) or number(value)
        if not valid:
            raise ValueError(f"invalid study setting: {key}")
    settings = Settings(**data)
    if settings.protection_quantile is None or settings.horizon > WEEKS or settings.season_length > 48:
        raise ValueError("the industrial design requires shared protection and a supported horizon and season")
    return settings


@dataclass(frozen=True)
class Design:
    split: str
    indices: tuple[int, ...]
    settings: Settings
    max_calls: int
    wall_seconds: float
    frozen_sha256: str | None = None

    def __post_init__(self):
        valid_indices = bool(self.indices) and all(integer(i) for i in self.indices)
        if self.split == "pilot":
            valid_indices = valid_indices and self.indices == PILOT_INDICES[:len(self.indices)]
            valid_proof = self.frozen_sha256 is None
        elif self.split == "heldout":
            valid_indices = valid_indices and self.indices == tuple(range(HOLDOUT_START, HOLDOUT_START + len(self.indices)))
            valid_proof = checksum(self.frozen_sha256)
        else:
            raise ValueError("unknown industrial study split")
        if (not valid_indices or not valid_proof or not integer(len(self.indices), 1, MAX_BLOCKS)
                or not integer(self.max_calls, len(self.indices) * CALLS_PER_BLOCK, MAX_CALLS)
                or not number(self.wall_seconds) or not 0 < self.wall_seconds <= MAX_SECONDS):
            raise ValueError("study indices or resource budget are invalid")
        parse_settings(asdict(self.settings))

    def fields(self):
        return {
            "split": self.split, "indices": list(self.indices), "settings": asdict(self.settings),
            "max_calls": self.max_calls, "wall_seconds": self.wall_seconds,
            "frozen_protocol_sha256": self.frozen_sha256,
        }


def required_sample(upper_sd, width):
    def fits(n):
        return student_t.ppf(1 - .05 / (2 * len(ENDPOINTS)), n - 1) * upper_sd / sqrt(n) <= width

    left, right = 2, 100_001
    while left < right:
        mid = (left + right) // 2
        if fits(mid):
            right = mid
        else:
            left = mid + 1
    return left if left <= 100_000 else None


def precision_rows(paired):
    rows = []
    for endpoint, values in zip(ENDPOINTS, paired, strict=True):
        if (not isinstance(values, list) or len(values) != len(PILOT_INDICES)
                or any(not number(value, -1e18) or abs(value) > 1e18 for value in values)):
            raise ValueError("pilot precision endpoints require 12 finite paired values")
        scenario, contrast, metric = endpoint
        if metric == "fill_rate" and any(abs(value) > 1 for value in values):
            raise ValueError("pilot fill differences must lie in [-1, 1]")
        sd = float(np.std(values, ddof=1))
        upper = sd * sqrt((len(PILOT_INDICES) - 1) / chi2.ppf(.20, len(PILOT_INDICES) - 1))
        width = TARGET_WIDTH[metric]
        rows.append(dict(scenario=scenario, contrast=contrast, metric=metric, sd=sd, upper_sd=upper,
                         target_half_width=width, required_n=required_sample(upper, width)))
    return rows


def make_protocol(settings, pilot, source_digest, max_calls, wall_seconds):
    if (not integer(max_calls, CALLS_PER_BLOCK, MAX_CALLS)
            or not number(wall_seconds) or not 60 < wall_seconds <= MAX_SECONDS):
        raise ValueError("invalid confirmation resource budget")
    if (not object_fields(pilot, "indices", "source_commit", "manifest_sha256", "episode_sha256",
                         "block_checksums", "block_seconds", "paired_differences")
            or json_bytes(pilot["indices"]) != json_bytes(PILOT_INDICES)
            or not checksum(pilot["source_commit"], 40)
            or not all(checksum(pilot[key]) for key in ("manifest_sha256", "episode_sha256"))
            or not isinstance(pilot["block_checksums"], list)
            or len(pilot["block_checksums"]) != len(PILOT_INDICES)
            or len(set(item for item in pilot["block_checksums"] if checksum(item))) != len(PILOT_INDICES)
            or not isinstance(pilot["block_seconds"], list)
            or len(pilot["block_seconds"]) != len(PILOT_INDICES)
            or any(not number(value) or not 0 < value <= MAX_SECONDS for value in pilot["block_seconds"])
            or not isinstance(pilot["paired_differences"], list) or len(pilot["paired_differences"]) != len(ENDPOINTS)):
        raise ValueError("invalid precision pilot lineage or sample")
    precision = precision_rows(pilot["paired_differences"])
    required = max(64, max(item["required_n"] or 100_001 for item in precision))
    block_seconds = float(np.quantile(pilot["block_seconds"], .95)) * 1.25
    affordable = min(MAX_BLOCKS, max_calls // CALLS_PER_BLOCK, floor((wall_seconds - 60) / block_seconds))
    n = min(required, affordable)
    if n < 1:
        raise ValueError("budget cannot fund a complete paired realization")
    return {
        "version": SCHEMA, "source_digest": source_digest, "root_seed": ROOT_SEED, "holdout_split": "heldout",
        "holdout_indices": list(range(HOLDOUT_START, HOLDOUT_START + n)), "scenarios": list(SCENARIOS),
        "weeks": WEEKS, "variants": [*VARIANTS, "D"], "pilot": pilot, "precision": precision,
        "precision_method": PRECISION_METHOD, "required_n": required, "affordable_n": affordable,
        "target_width_met_in_plan": n >= required, "block_p95_with_25pct_headroom_seconds": block_seconds,
        "max_calls": max_calls, "wall_seconds": wall_seconds, "planned_calls": n * CALLS_PER_BLOCK,
        "workers": 1, "primary_cost_units": "modeled BRL", "settings": asdict(settings),
        "oracle_time_limit": ORACLE_LIMIT,
    }


def git(*args, root):
    try:
        return subprocess.check_output(("git", "-C", str(root), *args), stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError("cannot resolve committed study or pilot provenance") from exc


def validate_pilot_revision(commit, root):
    current = git("rev-parse", "HEAD:src/supply_optimizer", root=root)
    git("merge-base", "--is-ancestor", commit, "HEAD", root=root)
    if git("rev-parse", f"{commit}:src/supply_optimizer", root=root) != current:
        raise ValueError("pilot revision must contain the unchanged study implementation")


def verify_protocol(protocol, source_digest):
    if not isinstance(protocol, dict) or type(protocol.get("version")) is not int or protocol["version"] != SCHEMA:
        raise ValueError("unsupported frozen study version; use the original source SHA for archived evidence")
    if protocol.get("source_digest") != source_digest:
        raise ValueError("frozen protocol source differs from the installed implementation")
    try:
        settings = parse_settings(protocol["settings"])
        expected = make_protocol(settings, protocol["pilot"], source_digest,
                                 protocol["max_calls"], protocol["wall_seconds"])
        # Recompute derived floating-point values across reference platforms.
        for actual, reference in zip(protocol["precision"], expected["precision"], strict=True):
            for name in ("sd", "upper_sd"):
                if not number(actual[name]) or not isclose(actual[name], reference[name], rel_tol=1e-12):
                    raise ValueError("frozen pilot dispersion does not reconcile")
                reference[name] = actual[name]
        headroom = "block_p95_with_25pct_headroom_seconds"
        if not number(protocol[headroom]) or not isclose(protocol[headroom], expected[headroom], rel_tol=1e-12):
            raise ValueError("frozen budget does not reconcile with pilot timing")
        expected[headroom] = protocol[headroom]
        if json_bytes(protocol) != json_bytes(expected):
            raise ValueError("frozen design, precision or resource fields do not match the study contract")
    except (AttributeError, KeyError, OverflowError, TypeError) as exc:
        raise ValueError("invalid frozen study contract") from exc
    return settings


def committed_design(path):
    path = Path(path).resolve()
    root = Path(__file__).resolve().parents[3]
    if source_revision()["dirty"] is not False:
        raise ValueError("confirmation requires a clean checkout and a committed frozen protocol")
    try:
        tracked = path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError("frozen protocol must be tracked in this checkout") from exc
    committed = git("show", f"HEAD:{tracked}", root=root)
    # The Git blob is the reference. Allow only the standard CRLF checkout conversion.
    if path.read_bytes().replace(b"\r\n", b"\n") != committed:
        raise ValueError("local frozen protocol differs from the committed bytes")
    protocol = read_json(path)
    settings = verify_protocol(protocol, evidence_source())
    validate_pilot_revision(protocol["pilot"]["source_commit"], root)
    return Design(protocol["holdout_split"], tuple(protocol["holdout_indices"]), settings,
                  protocol["max_calls"], protocol["wall_seconds"], digest(committed))
