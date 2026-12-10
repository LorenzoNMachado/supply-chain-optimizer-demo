"""Budgeted industrial study execution and reporting from verified paired ledgers."""

from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
import platform
from tempfile import NamedTemporaryFile
from time import perf_counter, time

import numpy as np
import pandas as pd
import scipy
from scipy.stats import t as student_t

from ..artifacts import source_revision
from ..prospective.checkpoint import digest, json_bytes, peak_rss_bytes, read_json, write_json
from ..prospective.environment import ROOT_SEED
from ..prospective.reports import breach_interval, paired_summary, tails
from ..prospective.simulation import run_episode, run_oracle
from ..solver import backend_version
from .sources import file_hash
from .study_checkpoint import episodes_for, paths, publish_block, read_block, realized_rows, variant_settings
from .study_design import (
    CALLS_PER_BLOCK, ENDPOINTS, MAX_CALLS, MAX_SECONDS, METRICS, ORACLE_LIMIT, PILOT_INDICES,
    PRIMARY, SCENARIOS, SCHEMA, TARGET_WIDTH, VARIANTS, WEEKS, Design, checksum, committed_design,
    evidence_source, integer, make_protocol, number, object_fields, parse_settings, validate_pilot_revision,
)


CONTRASTS = (*PRIMARY, "B0-A0", "C0-B0", "A1-A0", "B1-B0", "C1-C0")
PROTOCOL_FIELDS = (
    "schema_version", "split", "indices", "settings", "max_calls", "wall_seconds", "frozen_protocol_sha256",
    "weeks", "seed", "source_digest", "source", "runtime", "scenarios", "variants", "workers",
    "call_reservation_per_block", "oracle_time_limit",
)


def run_variants(episode, settings, *, names=VARIANTS, oracle=True):
    results = {
        name: run_episode(episode, name[0], variant_settings(name, settings))
        for name in names
    }
    protected = [results[name] for name in results if name.endswith("1")]
    if len(protected) > 1:
        for week in zip(*(result.forecasts for result in protected), strict=True):
            if any(not np.array_equal(item.safety_stock, week[0].safety_stock) for item in week[1:]):
                raise ValueError("policies using protection received different stock targets")
    if oracle:
        results["D"] = run_oracle(episode, replace(settings, time_limit=ORACLE_LIMIT),
                                  witnesses=tuple(results.values()))
    return results


def _runtime():
    return {"python": platform.python_version(), "numpy": np.__version__, "scipy": scipy.__version__,
            "pandas": pd.__version__, "highs": backend_version(), "platform": platform.platform(),
            "processor": platform.processor(), "logical_cpus": os.cpu_count(),
            "thread_env": {key: os.environ.get(key) for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")}}


def _protocol(design):
    return {
        **design.fields(), "schema_version": SCHEMA, "weeks": WEEKS, "seed": ROOT_SEED,
        "source_digest": evidence_source(), "source": source_revision(), "runtime": _runtime(),
        "scenarios": list(SCENARIOS), "variants": [*VARIANTS, "D"], "workers": 1,
        "call_reservation_per_block": CALLS_PER_BLOCK, "oracle_time_limit": ORACLE_LIMIT,
    }


def _manifest_protocol(manifest):
    if not isinstance(manifest, dict) or not integer(manifest.get("schema_version"), SCHEMA, SCHEMA):
        raise ValueError("unsupported industrial study schema; use the original source SHA for archived evidence")
    try:
        protocol = {key: manifest[key] for key in PROTOCOL_FIELDS}
        source = protocol["source"]
        if (not object_fields(source, "commit", "dirty")
                or (source["dirty"] is not None and type(source["dirty"]) is not bool)
                or (source["commit"] is not None and not checksum(source["commit"], 40))):
            raise ValueError("invalid study source identity")
        if not isinstance(protocol["indices"], list):
            raise ValueError("invalid study indices")
        design = Design(protocol["split"], tuple(protocol["indices"]), parse_settings(protocol["settings"]),
                        protocol["max_calls"], protocol["wall_seconds"], protocol["frozen_protocol_sha256"])
        signature = digest(json_bytes(protocol))
        expected = _protocol(design) | {"source": source, "runtime": protocol["runtime"]}
        if (json_bytes(expected) != json_bytes(protocol) or manifest["signature"] != signature
                or not isinstance(protocol["runtime"], dict)):
            raise ValueError("saved study protocol or signature mismatch")
        completed = manifest["completed_indices"]
        if (not isinstance(completed, list) or json_bytes(completed) != json_bytes(design.indices[:len(completed)])
                or manifest["status"] != ("complete" if len(completed) == len(design.indices) else "budget_exhausted")):
            raise ValueError("saved study completion does not match its index ledger")
    except (KeyError, TypeError, OverflowError) as exc:
        raise ValueError("invalid industrial study manifest") from exc
    return design, protocol, signature


@contextmanager
def _locked(directory):
    """Serialize writers, with lock release by the OS after an interrupted run."""
    with (directory / ".study.lock").open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if not stream.tell():
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            lock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            lock = lambda: fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(stream, fcntl.LOCK_UN)
        try:
            lock()
        except OSError as exc:
            raise ValueError("industrial study directory already has an active writer") from exc
        try:
            yield
        finally:
            stream.seek(0)
            unlock()


def _progress(directory, design, signature):
    path = directory / "progress.json"
    state = read_json(path) if path.exists() else {
        "schema_version": SCHEMA, "signature": signature, "reservations": [], "elapsed_seconds": 0., "pending": None,
    }
    if (not object_fields(state, "schema_version", "signature", "reservations", "elapsed_seconds", "pending")
            or not integer(state["schema_version"], SCHEMA, SCHEMA) or state["signature"] != signature
            or not number(state["elapsed_seconds"]) or not isinstance(state["reservations"], list)):
        raise ValueError("invalid study progress or resume identity; archived studies require the original source SHA")
    attempts = state["reservations"]
    if (len(attempts) * CALLS_PER_BLOCK > design.max_calls or any(not integer(item) for item in attempts)
            or attempts != sorted(attempts)):
        raise ValueError("invalid study call reservations")
    reserved = list(dict.fromkeys(attempts))
    if reserved != list(design.indices[:len(reserved)]):
        raise ValueError("study reservations must follow the complete index schedule")
    pending = state["pending"]
    if pending is not None and (
        not object_fields(pending, "index", "started_at") or not reserved or not integer(pending["index"])
        or pending["index"] != reserved[-1] or not number(pending["started_at"]) or pending["started_at"] > time()
    ):
        raise ValueError("invalid pending block reservation")

    expected = {paths(directory, index)[0] for index in reserved}
    actual = set(directory.glob("block-*.json"))
    completed = [index for index in reserved if paths(directory, index)[0] in actual]
    if (actual - expected or completed != reserved[:len(completed)] or len(reserved) - len(completed) > 1
            or set(directory.glob("plans-*.npz")) - {paths(directory, index)[1] for index in reserved}):
        raise ValueError("unexpected, incomplete or unreserved study checkpoint")
    if not path.exists() and (directory / "manifest.json").exists():
        raise ValueError("study manifest has no progress reservation ledger")
    return state, completed


def _block(directory, protocol, signature, index, settings):
    start = perf_counter()
    episodes = episodes_for(protocol, index)
    results = {scenario: run_variants(episode, settings) for scenario, episode in episodes.items()}
    return publish_block(directory, protocol, signature, index, episodes, results, settings, perf_counter() - start)


def _existing_manifest(directory, signature, completed, reservations):
    path = directory / "manifest.json"
    if path.exists():
        manifest = read_json(path)
        _manifest_protocol(manifest)
        previous = manifest["completed_indices"]
        if (manifest["signature"] != signature or previous != completed[:len(previous)]
                or not integer(manifest.get("reserved_calls"), len(previous) * CALLS_PER_BLOCK,
                               len(reservations) * CALLS_PER_BLOCK)
                or manifest["reserved_calls"] % CALLS_PER_BLOCK):
            raise ValueError("saved study manifest conflicts with the reservation ledger")
        return manifest
    return None


def verify_saved_block(directory, index):
    """Rebuild a saved version-2 block from the frozen actions, without a solver."""
    directory = Path(directory)
    with _locked(directory):
        manifest = read_json(directory / "manifest.json")
        design, protocol, signature = _manifest_protocol(manifest)
        state, completed = _progress(directory, design, signature)
        if (manifest["completed_indices"] != completed or not integer(index) or index not in completed
                or manifest.get("reserved_calls") != len(state["reservations"]) * CALLS_PER_BLOCK):
            raise ValueError("saved block is not consistently published in the study manifest")
        block = read_block(directory, protocol, signature, index, design.settings)
        checksums = manifest.get("block_checksums")
        if (not isinstance(checksums, list) or len(checksums) != len(completed)
                or checksums[completed.index(index)] != block["checksum"]):
            raise ValueError("saved block differs from its published manifest checksum")
        return sum(row["weeks_with_outcomes"] > 0 for row in block["rows"])


def _write_csv(path, frame):
    with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        frame.to_csv(temporary, index=False, lineterminator="\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _ordered_frame(rows):
    frame = pd.DataFrame(rows)
    return frame.reindex(sorted(frame.columns), axis="columns")


def _primary_values(pairs, indices):
    primary = pairs[pairs["contrast"].isin(PRIMARY) & pairs["metric"].isin(METRICS)]
    groups = primary.groupby(["scenario", "contrast", "metric"])
    if set(groups.groups) != set(ENDPOINTS):
        raise ValueError("exactly eight primary precision endpoints are required")
    values = []
    for endpoint in ENDPOINTS:
        frame = groups.get_group(endpoint).sort_values("index")
        if frame["index"].tolist() != list(indices) or not np.isfinite(frame["difference"]).all():
            raise ValueError("primary endpoint is missing finite paired block observations")
        values.append(frame["difference"].tolist())
    return values


def _publish_study(directory, protocol, signature, design, blocks, state):
    completed = [block["index"] for block in blocks]
    complete = completed == list(design.indices)
    rows = _ordered_frame([row for block in blocks for row in block["rows"]])
    segments = _ordered_frame([row for block in blocks for row in block["segments"]])
    precision_met = False
    if blocks:
        _primary_values(paired_differences(rows, PRIMARY), completed)
        summary = write_analysis(rows, directory)
        primary = {(row["scenario"], row["contrast"], row["metric"]): row for row in summary if row["primary"]}
        precision_met = complete and set(primary) == set(ENDPOINTS) and all(
            row["n"] == len(design.indices) and number(row["half_width"])
            and row["half_width"] <= TARGET_WIDTH[key[-1]] for key, row in primary.items()
        )
    _write_csv(directory / "episodes.csv", rows)
    _write_csv(directory / "segments.csv", segments)
    metadata = protocol | {
        "signature": signature, "status": "complete" if complete else "budget_exhausted",
        "completed_indices": completed, "reserved_calls": len(state["reservations"]) * CALLS_PER_BLOCK,
        "solver_calls": sum(block["solver_calls"] for block in blocks),
        "elapsed_seconds": state["elapsed_seconds"], "block_seconds": [block["seconds"] for block in blocks],
        "block_checksums": [block["checksum"] for block in blocks], "peak_rss_bytes": peak_rss_bytes(),
        "timeouts": int(rows["timeouts"].sum()) if blocks else 0,
        "fallbacks": int(rows["fallback_count"].sum()) if blocks else 0,
        "simultaneous_precision_met": precision_met, "episode_csv_sha256": file_hash(directory / "episodes.csv"),
    }
    write_json(directory / "manifest.json", metadata)
    return metadata


def _execute(output, design):
    directory = Path(output)
    directory.mkdir(parents=True, exist_ok=True)
    protocol = _protocol(design)
    signature = digest(json_bytes(protocol))
    state_path = directory / "progress.json"
    with _locked(directory):
        start = perf_counter()
        state, completed = _progress(directory, design, signature)
        published = _existing_manifest(directory, signature, completed, state["reservations"])
        blocks = [read_block(directory, protocol, signature, index, design.settings) for index in completed]
        if published is not None:
            claimed = published["completed_indices"]
            if published.get("block_checksums") != [block["checksum"] for block in blocks[:len(claimed)]]:
                raise ValueError("saved blocks differ from their published manifest checksums")
        elapsed = state["elapsed_seconds"]
        if state["pending"] is not None:
            # Conservatively charge the interrupted attempt, even when its duration is unknown.
            elapsed += time() - state["pending"]["started_at"]
        for index in design.indices[len(completed):]:
            elapsed_now = elapsed + perf_counter() - start
            if elapsed_now >= design.wall_seconds or (len(state["reservations"]) + 1) * CALLS_PER_BLOCK > design.max_calls:
                break
            state["reservations"].append(index)
            state["pending"] = {"index": index, "started_at": time()}
            state["elapsed_seconds"] = elapsed_now
            write_json(state_path, state)
            block = _block(directory, protocol, signature, index, design.settings)
            blocks.append(block)
            state["pending"] = None
            state["elapsed_seconds"] = elapsed + perf_counter() - start
            write_json(state_path, state)
            print(f"{design.split} block {index}: {block['seconds']:.2f}s ({len(blocks)}/{len(design.indices)})", flush=True)
        state["pending"] = None
        state["elapsed_seconds"] = elapsed + perf_counter() - start
        write_json(state_path, state)
        return _publish_study(directory, protocol, signature, design, blocks, state)


def run_blocks(output, *, split, count, settings, max_calls, wall_seconds):
    """Run a precision pilot. Confirmation dispatch requires a committed protocol."""
    if split != "pilot" or not integer(count, 1, len(PILOT_INDICES)):
        raise ValueError("run_blocks accepts pilot indices only; use confirm for a committed held-out study")
    return _execute(output, Design(split, PILOT_INDICES[:count], settings, max_calls, wall_seconds))


def paired_differences(rows, contrasts=CONTRASTS):
    indexed = rows.set_index(["scenario", "index", "variant"])
    output = []
    for scenario in sorted(rows["scenario"].unique()):
        table = indexed.loc[scenario].unstack("variant")
        for name in contrasts:
            left, right = name.split("-")
            if ("fill_rate", left) not in table or ("fill_rate", right) not in table:
                continue
            for metric in (*METRICS, "realized_operating_cost", "lost_sales_penalty", "lost_sales_units"):
                differences = table[metric, left] - table[metric, right]
                for index, value in differences.items():
                    output.append(dict(scenario=scenario, index=int(index), contrast=name, metric=metric, difference=value))
    return pd.DataFrame(output, columns=["scenario", "index", "contrast", "metric", "difference"])


def write_analysis(rows, output):
    pairs = paired_differences(rows)
    _write_csv(output / "pairs.csv", pairs)
    stats = []
    for (scenario, name, metric), group in pairs.groupby(["scenario", "contrast", "metric"]):
        results = paired_summary(group["difference"])
        results.pop("improvement_fraction")
        primary = scenario in SCENARIOS and name in PRIMARY and metric in METRICS
        n = results["n"]
        alpha = .05/8 if primary else .05
        width = float(student_t.ppf(1-alpha/2, n-1) * results["sd"] / n**.5) if n > 1 else None
        stats.append(dict(scenario=scenario, contrast=name, metric=metric, primary=primary,
                          half_width=width, lower=results["mean"]-width if width is not None else None,
                          upper=results["mean"]+width if width is not None else None,
                          positive_fraction=float((group["difference"] > 0).mean()), **results))
    _write_csv(output / "paired_statistics.csv", pd.DataFrame(stats))
    risks = []
    for (scenario, variant), group in rows.groupby(["scenario", "variant"]):
        valid = group.dropna(subset=["total_realized_modeled_cost", "fill_rate"])
        risks.append(dict(scenario=scenario, variant=variant, cost=tails(valid["total_realized_modeled_cost"]),
                          shortage=tails(valid["lost_sales_units"]), service=breach_interval(valid["fill_rate"])))
    write_json(output / "risk.json", risks)
    if "clairvoyance_gap_upper" in rows:
        reference = rows[rows.variant == "C1"]
        grouped = reference.groupby("scenario")
        bounds = grouped[["clairvoyance_gap_lower", "clairvoyance_gap_upper"]].agg(["count", "mean"])
        _write_csv(output / "information_gaps.csv", bounds.reset_index())
    return stats


def freeze(pilot, output, *, max_calls=MAX_CALLS, wall_seconds=MAX_SECONDS):
    pilot, output = Path(pilot), Path(output)
    if output.exists():
        raise ValueError("a frozen protocol may not be overwritten")
    with _locked(pilot):
        manifest_path = pilot / "manifest.json"
        manifest = read_json(manifest_path)
        design, protocol, signature = _manifest_protocol(manifest)
        state, completed = _progress(pilot, design, signature)
        if (design.split != "pilot" or design.indices != PILOT_INDICES or completed != list(PILOT_INDICES)
                or manifest["completed_indices"] != completed or state["pending"] is not None
                or manifest["source"]["dirty"] is not False or source_revision()["dirty"] is not False):
            raise ValueError("freeze requires the completed 12-block clean pilot of the current study")
        root = Path(__file__).resolve().parents[3]
        validate_pilot_revision(manifest["source"]["commit"], root)
        blocks = [read_block(pilot, protocol, signature, index, design.settings) for index in completed]
        rows = _ordered_frame([row for block in blocks for row in block["rows"]])
        episode_hash = digest(rows.to_csv(index=False, lineterminator="\n").encode("utf-8"))
        if (manifest["episode_csv_sha256"] != file_hash(pilot / "episodes.csv")
                or digest((pilot / "episodes.csv").read_bytes().replace(b"\r\n", b"\n")) != episode_hash
                or manifest["block_checksums"] != [block["checksum"] for block in blocks]
                or manifest["block_seconds"] != [block["seconds"] for block in blocks]
                or manifest["reserved_calls"] != len(state["reservations"]) * CALLS_PER_BLOCK
                or manifest["solver_calls"] != sum(block["solver_calls"] for block in blocks)):
            raise ValueError("pilot manifest or published episodes do not match the verified block ledger")
        lineage = {
            "source_commit": manifest["source"]["commit"], "manifest_sha256": file_hash(manifest_path),
            "episode_sha256": manifest["episode_csv_sha256"], "indices": completed,
            "block_checksums": manifest["block_checksums"], "block_seconds": manifest["block_seconds"],
            "paired_differences": _primary_values(paired_differences(rows, PRIMARY), completed),
        }
        frozen = make_protocol(design.settings, lineage, protocol["source_digest"], max_calls, wall_seconds)
    write_json(output, frozen)
    return frozen


def confirm(frozen, output):
    return _execute(output, committed_design(frozen))
