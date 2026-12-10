
"""Offline adapter for Daqing Chen's Online Retail II sales records."""

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile

import numpy as np

from ..artifacts import source_revision
from ..prospective.checkpoint import digest, json_bytes, read_json, write_json
from ..prospective.environment import Episode, Event, GroundTruth
from ..prospective.state import Network, State
from .backtest import forward_fill
from .sources import RETAIL_SHA, RETAIL_URL, acquire


MEMBER = "online_retail_II.xlsx"
HEADER = ("Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country")
SHEETS = ("Year 2009-2010", "Year 2010-2011")
PRODUCT = re.compile(r"\d{5}[A-Z]{0,3}")
# The newer sheet owns overlap on and after this date.
SHEET_BOUNDARY = date(2010, 12, 1)
PANEL_SCHEMA = 2
PANEL_ARRAYS = {"values", "observed", "availability_known"}


@dataclass(frozen=True)
class RetailDesign:
    start: str = "2009-12-07"
    train: int = 60
    validation: int = 22
    test: int = 22
    skus: int = 20
    markets: int = 3
    min_main_weeks: int = 20
    min_other_weeks: int = 4
    network_seed: int = 601224

    @property
    def weeks(self):
        return self.train + self.validation + self.test


@dataclass(frozen=True)
class SalesPanel:
    values: np.ndarray
    observed: np.ndarray
    availability_known: np.ndarray
    manifest: dict

    @property
    def design(self):
        return RetailDesign(**self.manifest["design"])


def rows_from_archive(archive):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("install requirements-industrial.txt to read the released workbook") from exc
    with ZipFile(archive) as bundle:
        if bundle.namelist() != [MEMBER]:
            raise ValueError("unexpected Online Retail II archive members")
        workbook_bytes = bundle.read(MEMBER)
    workbook = load_workbook(BytesIO(workbook_bytes), read_only=True, data_only=True)
    if tuple(workbook.sheetnames) != SHEETS:
        workbook.close()
        raise ValueError("unexpected Online Retail II workbook sheets")

    def records():
        try:
            for sheet in workbook:
                lines = sheet.values
                if tuple(next(lines)) != HEADER:
                    raise ValueError(f"unexpected header in {sheet.title}")
                for invoice, sku, _, quantity, timestamp, _, _, country in lines:
                    yield sheet.title, invoice, sku, quantity, timestamp, country
        finally:
            workbook.close()

    return records(), sha256(workbook_bytes).hexdigest()


def build_panel(rows, design=RetailDesign()):
    start = date.fromisoformat(design.start)
    if start.weekday() != 0 or min(design.train, design.validation, design.test, design.skus, design.markets) < 1:
        raise ValueError("positive chronological windows must start on a Monday")
    count, units = Counter(), Counter()
    days = [set() for _ in range(design.weeks)]
    for sheet, invoice, sku, quantity, timestamp, country in rows:
        count["source_rows"] += 1
        if not isinstance(timestamp, datetime):
            count["missing_date"] += 1
            continue
        day = timestamp.date()
        if sheet == SHEETS[0] and day >= SHEET_BOUNDARY:
            count["older_sheet_overlap"] += 1
            continue
        week = (day - start).days // 7
        if not 0 <= week < design.weeks:
            count["outside_complete_weeks"] += 1
            continue
        days[week].add(day)
        if type(quantity) not in (int, float) or not np.isfinite(quantity) or int(quantity) != quantity:
            count["invalid_quantity"] += 1
        elif str(invoice).strip().upper().startswith("C") or quantity < 0:
            count["cancel_or_return_rows"] += 1
            if quantity < 0:
                count["return_units"] -= int(quantity)
        elif quantity == 0:
            count["zero_quantity"] += 1
        else:
            sku = str(sku).strip().upper()
            market = country.strip() if isinstance(country, str) else ""
            if not market or market.casefold() == "unspecified":
                count["unknown_market"] += 1
            elif not PRODUCT.fullmatch(sku):
                count["non_merchandise_code"] += 1
            else:
                units[market, sku, week] += int(quantity)
                count["selected_input_rows"] += 1

    market_volume = Counter()
    for (market, _, week), quantity in units.items():
        if week < design.train:
            market_volume[market] += quantity
    markets = sorted(market_volume, key=lambda key: (-market_volume[key], key))[:design.markets]
    if len(markets) != design.markets:
        raise ValueError("not enough training-supported market groups")
    support, sku_volume = Counter(), Counter()
    for (market, sku, week), quantity in units.items():
        if week < design.train and market in markets:
            support[market, sku] += 1
            sku_volume[sku] += quantity
    eligible = [
        sku for sku in sku_volume
        if support[markets[0], sku] >= design.min_main_weeks
        and all(support[market, sku] >= design.min_other_weeks for market in markets[1:])
    ]
    skus = sorted(eligible, key=lambda sku: (-sku_volume[sku], sku))[:design.skus]
    if not skus:
        raise ValueError("no SKUs meet the predefined training-only support thresholds")
    values = np.array([[[units[market, sku, week] for week in range(design.weeks)] for sku in skus]
                       for market in markets], dtype=np.float64)
    observed = np.broadcast_to(np.array([bool(bucket) for bucket in days]), values.shape).copy()
    dates = [(start + timedelta(weeks=week)).isoformat() for week in range(design.weeks)]
    manifest = {
        "schema_version": PANEL_SCHEMA, "design": asdict(design), "markets": markets, "skus": skus, "week_start": dates,
        "counts": dict(count), "observed_days_per_week": list(map(len, days)),
        "eligible_skus": len(eligible), "selected_panel_units_by_split": [
            float(values[..., :design.train].sum()),
            float(values[..., design.train:design.train+design.validation].sum()),
            float(values[..., design.train+design.validation:].sum()),
        ],
        "observed_fields": ["merchandise_code", "customer_country", "transaction_week", "recorded_positive_units"],
        "estimated_fields": ["weekly_recorded_sales", "historical_forecasts", "storage_capacity_and_initial_stock"],
        "synthetic_fields": ["plant_ids", "network", "processing_rates", "unit_costs", "lost_sales_valuation", "events"],
        "scope": "recorded-sales proxy; inventory and product availability unknown",
    }
    return SalesPanel(values, observed, np.zeros(values.shape, dtype=bool), manifest)


def prepare(archive, directory):
    source = acquire(archive, RETAIL_URL, RETAIL_SHA)
    rows, checksum = rows_from_archive(source)
    panel = build_panel(rows)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(directory / "panel.npz", values=panel.values, observed=panel.observed,
                        availability_known=panel.availability_known)
    panel_values = {"values": panel.values, "observed": panel.observed, "availability_known": panel.availability_known}
    manifest = panel.manifest | {
        "source": {
            "author": "Daqing Chen", "citation": "Chen, D. (2012). Online Retail II [Dataset]. UCI.",
            "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "landing_page": "https://doi.org/10.24432/C5CG6D", "archive_url": RETAIL_URL, "archive_sha256": RETAIL_SHA,
            "member": MEMBER, "member_sha256": checksum,
            "prepared_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reuse_decision": "Official UCI license permits reuse and adaptation with attribution.",
        },
        "transform_source": source_revision(),
    }
    manifest["panel_sha256"] = panel_digest(manifest, panel_values)
    write_json(directory / "lineage.json", manifest)
    return manifest


def panel_digest(manifest, arrays):
    metadata = {key: value for key, value in manifest.items() if key != "panel_sha256"}
    return digest(json_bytes({"metadata": metadata, "arrays": arrays}))


def _validate_panel(manifest, arrays):
    try:
        design = RetailDesign(**manifest["design"])
        if (type(design.start) is not str or any(type(value) is not int or value < 1
                for key, value in asdict(design).items() if key not in {"start", "network_seed"})
                or type(design.network_seed) is not int or design.network_seed < 0):
            raise ValueError("invalid retail panel design")
        start = date.fromisoformat(design.start)
        dates = [(start + timedelta(weeks=i)).isoformat() for i in range(design.weeks)]
        markets, skus, coverage = (manifest[name] for name in ("markets", "skus", "observed_days_per_week"))
        if (start.weekday() != 0 or manifest["week_start"] != dates
                or not isinstance(markets, list) or len(markets) != design.markets
                or any(type(value) is not str or not value.strip() for value in markets)
                or len(set(markets)) != len(markets) or not isinstance(skus, list) or not 1 <= len(skus) <= design.skus
                or any(type(value) is not str or not PRODUCT.fullmatch(value) for value in skus)
                or len(set(skus)) != len(skus)
                or not isinstance(coverage, list) or len(coverage) != design.weeks
                or any(type(value) is not int or not 0 <= value <= 7 for value in coverage)):
            raise ValueError("invalid retail panel positional metadata")
        source = manifest["source"]
        if (source["author"] != "Daqing Chen" or source["license"] != "CC BY 4.0"
                or source["archive_url"] != RETAIL_URL or source["archive_sha256"] != RETAIL_SHA
                or source["member"] != MEMBER or not re.fullmatch("[0-9a-f]{64}", source["member_sha256"])):
            raise ValueError("invalid retail source provenance")
        shape = (len(markets), len(skus), design.weeks)
        if any(value.shape != shape for value in arrays.values()):
            raise ValueError("retail panel arrays disagree with their labeled dimensions")
        values, observed, known = (arrays[name] for name in ("values", "observed", "availability_known"))
        if (values.dtype != np.dtype("<f8") or observed.dtype != np.dtype(bool) or known.dtype != np.dtype(bool)
                or not np.isfinite(values).all() or (values < 0).any() or known.any()
                or not np.array_equal(observed, np.broadcast_to(np.asarray(coverage) > 0, shape))
                or np.any(values[~observed])):
            raise ValueError("invalid retail panel values or observation masks")
        groups = np.split(values, (design.train, design.train + design.validation), axis=-1)
        if manifest["selected_panel_units_by_split"] != [float(group.sum()) for group in groups]:
            raise ValueError("retail panel split totals do not reconcile")
    except (KeyError, OverflowError, TypeError) as exc:
        raise ValueError("invalid retail panel metadata") from exc


def load_panel(directory):
    directory = Path(directory)
    manifest = read_json(directory / "lineage.json")
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != PANEL_SCHEMA):
        raise ValueError("unsupported retail panel schema; regenerate from the original archive with prepare-retail")
    with np.load(directory / "panel.npz", allow_pickle=False) as archive:
        if len(archive.files) != len(PANEL_ARRAYS) or set(archive.files) != PANEL_ARRAYS:
            raise ValueError("invalid retail panel array names")
        arrays = dict(archive)
    if panel_digest(manifest, arrays) != manifest.get("panel_sha256"):
        raise ValueError("retail panel metadata or array checksum mismatch")
    _validate_panel(manifest, arrays)
    return SalesPanel(**arrays, manifest=manifest)


def historical_episode(panel, split, *, outage=False):
    design = panel.design
    boundary = design.train if split == "validation" else design.train + design.validation
    length = design.validation if split == "validation" else design.test
    if split not in ("validation", "test"):
        raise ValueError("historical replay requires a validation or test partition")
    if not panel.observed[..., boundary:boundary+length].all():
        raise ValueError("historical settlement requires observed calendar coverage in the scored interval")
    training_weeks = panel.observed[..., :design.train].all(axis=(0, 1))
    if not training_weeks.any():
        raise ValueError("no fully observed weeks to calibrate the synthetic network")
    training = panel.values[..., :design.train][..., training_weeks]
    dc, sku = training.shape[:2]
    rng = np.random.default_rng(design.network_seed)
    hours = rng.uniform(.06, .14, (dc, sku))
    volume = training.sum(axis=1)
    usage = np.einsum("dkt,dk->dt", training, hours)
    storage = np.ceil(np.quantile(volume, .85, axis=1) * 1.40)
    capacity = np.quantile(usage, .85, axis=1) * 1.25
    opening = np.floor(np.minimum(training.mean(axis=2) * .20, storage[:, None] / sku))
    production = rng.uniform(8, 16, sku) * rng.uniform(.70, 1.30, (dc, sku))
    freight = rng.uniform(1.1, 3.1, (dc, dc))
    freight[np.diag_indices(dc)] *= .75
    network = Network(hours, capacity, production, freight, rng.uniform(.12, .35, sku),
                      rng.uniform(45, 65, sku), rng.uniform(100, 350, (dc, sku)), storage, np.arange(dc),
                      np.ones((dc, dc), bool), np.ones((dc, sku), bool))
    events = tuple(Event("capacity", t, t, t+1, 0, 0.) for t in (length//2, length//2+1) if t < length) if outage else ()
    history = forward_fill(panel.values[..., :boundary], panel.observed[..., :boundary])
    return Episode(network, State(opening, np.zeros((dc, sku), bool)), history,
                   GroundTruth(panel.values[..., boundary:boundary+length], events), panel.observed[..., :boundary])
