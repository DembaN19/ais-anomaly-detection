"""Ship-to-ship (STS) transfer candidates of one day, detected then assessed.

Two vessels transferring cargo are moored to each other: they move together. Two vessels merely
close at anchor do not: each swings around its own anchor, their headings diverge and the
distance between them varies. The detector therefore asks for more than proximity:

1. AIS quality: positions flagged by Silver, impossible jumps and MMSIs whose positions keep
   jumping (likely shared by two vessels) are left out, and only real positions count: a time
   bin is kept when both vessels reported within ``max_sync_s`` of each other, never an
   interpolated position.
2. Kinematic signature: close (``max_distance_m``), slow (``max_sog_kn``), long enough
   (``min_duration_s``), parallel or antiparallel headings, stable distance and stable bearing
   of one vessel seen from the other.
3. Context: service vessels (tugs, pilots, fishing...) are not candidates; a small vessel
   alongside a large one for a few hours is put apart as ``bunkering``; a port area or a
   declared mooring lowers the score without deleting the candidate.
4. Evidence: opposite draught changes of the two vessels, AIS gaps around the event.

``detect`` finds the events, ``assess`` scores them. The score is about the event only; the
risk of the vessels (flag, owner, sanctions, history) is assessed apart (``risk``), mixing the
two inflates alerts. A candidate is never proof of a transfer.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma import silver
from services.dma_pipeline.src.ais_dma.config import SERVICE_SHIP_TYPES
from services.dma_pipeline.src.ais_dma.events import _event_id, _provenance
from services.dma_pipeline.src.ais_dma.gold import EARTH_RADIUS_M, haversine_m

DETECTOR = "sts_candidate"
DETECTOR_VERSION = "3"
DETECT_COLUMNS = [
    "mmsi", "ts_utc", "latitude", "longitude", "sog", "heading", "ship_type", "quality_flags",
    "is_position_jump",
]  # fmt: skip
ASSESS_COLUMNS = [
    "mmsi", "ts_utc", "nav_status", "length", "draught", "is_ais_gap", "prev_ts_utc",
]  # fmt: skip
_BAD_POSITION = (
    silver.FLAG_TS_INVALID | silver.FLAG_TS_OUTSIDE_DAY | silver.FLAG_LAT_SENTINEL
    | silver.FLAG_LON_SENTINEL | silver.FLAG_COORD_OUT_OF_RANGE | silver.FLAG_MMSI_INVALID
)  # fmt: skip
_UTC = pa.timestamp("us", tz="UTC")
_US = 1_000_000
_PAIRED = ("mmsi", "ts", "lat", "lon", "sog", "heading")

STS_SCHEMA = pa.schema(
    [
        ("event_id", pa.string()),
        ("mmsi_a", pa.int64()),
        ("mmsi_b", pa.int64()),
        ("start_ts", _UTC),
        ("end_ts", _UTC),
        ("duration_s", pa.int64()),
        ("n_bins", pa.int64()),
        ("min_distance_m", pa.float64()),
        ("mean_distance_m", pa.float64()),
        ("distance_std_m", pa.float64()),
        ("heading_checked_bins", pa.int64()),
        ("heading_aligned_share", pa.float64()),
        ("bearing_std_deg", pa.float64()),
        ("mean_latitude", pa.float64()),
        ("mean_longitude", pa.float64()),
        ("max_sog_kn", pa.float64()),
        ("category", pa.string()),
        ("stationary_share", pa.float64()),
        ("in_port_area", pa.bool_()),
        ("draught_change_a_m", pa.float64()),
        ("draught_change_b_m", pa.float64()),
        ("dark_nearby", pa.bool_()),
        ("score", pa.float64()),
        ("excluded", pa.bool_()),
        ("exclusion_reason", pa.string()),
        ("detector", pa.string()),
        ("detector_version", pa.string()),
        ("parameters", pa.string()),
        ("source", pa.string()),
    ]
)
_ASSESSED = (
    "category", "stationary_share", "in_port_area", "draught_change_a_m", "draught_change_b_m",
    "dark_nearby", "score", "excluded", "exclusion_reason",
)  # fmt: skip


@dataclass(frozen=True)
class StsParams:
    """Thresholds of the detector (indicative values of the STS literature, see the runbook).

    Attributes:
        bin_s: Time resolution: each vessel is reduced to its last real position per bin.
        max_distance_m: Largest distance between the two vessels.
        max_sog_kn: Largest speed over ground of either vessel.
        min_duration_s: Shortest event (a cargo transfer often takes 12 to 48 h).
        max_missing_bins: Consecutive bins without a synchronous close pair tolerated in a run.
        max_sync_s: Largest time between the two vessels' positions of a bin.
        max_heading_diff_deg: Largest deviation from parallel or antiparallel headings.
        min_aligned_share: Share of the bins with both headings known that must be aligned.
        max_distance_std_m: Largest standard deviation of the distance over the event.
        max_bearing_std_deg: Largest circular standard deviation of the relative bearing.
        max_jump_share: Share of position jumps above which an MMSI is taken as shared.
        service_ship_types: Declared AIS types that are never candidates.
        max_moored_share: Share of the bins declared "Moored" above which it is excluded.
        bunker_max_length_m: Longest small vessel of a bunkering (about 5 000 GT).
        bunker_max_duration_s: Longest bunkering.
        draught_change_m: Smallest draught change counted as evidence.
        dark_window_s: Time around the event in which an AIS gap is counted as evidence.
    """

    bin_s: int = 600
    max_distance_m: float = 300.0
    max_sog_kn: float = 2.0
    min_duration_s: int = 4 * 3600
    max_missing_bins: int = 1
    max_sync_s: int = 300
    max_heading_diff_deg: float = 20.0
    min_aligned_share: float = 0.8
    max_distance_std_m: float = 50.0
    max_bearing_std_deg: float = 20.0
    max_jump_share: float = 0.05
    service_ship_types: tuple[str, ...] = SERVICE_SHIP_TYPES
    max_moored_share: float = 0.5
    bunker_max_length_m: float = 100.0
    bunker_max_duration_s: int = 12 * 3600
    draught_change_m: float = 0.3
    dark_window_s: int = 6 * 3600


def detect(features: pa.Table, params: StsParams) -> pa.Table:
    """Pairs of vessels that stay together, slow, for a sustained period (layers 1 and 2).

    Args:
        features: Gold features of the day, with at least DETECT_COLUMNS.
        params: Thresholds.

    Returns:
        One row per event with STS_SCHEMA; the assessed columns are left null (see ``assess``).
    """
    positions = _last_positions(features, params)
    if positions.num_rows < 2:
        return STS_SCHEMA.empty_table()
    pairs = _close_pairs(positions, params)
    if pairs.num_rows == 0:
        return STS_SCHEMA.empty_table()
    runs = _moving_together(_runs(pairs, params), params)
    if runs.num_rows == 0:
        return STS_SCHEMA.empty_table()
    return _events(runs, params)


def excluded_vessels(features: pa.Table, params: StsParams) -> pa.Array:
    """MMSIs left out: declared service vessels, and MMSIs whose positions keep jumping.

    Args:
        features: Gold features of the day (mmsi, ship_type, is_position_jump).
        params: Thresholds.

    Returns:
        The excluded MMSIs.
    """
    service = pc.is_in(features["ship_type"], value_set=pa.array(list(params.service_ship_types)))
    flags = pa.table(
        {
            "mmsi": features["mmsi"],
            "service": pc.cast(pc.fill_null(service, False), pa.int8()),
            "jump": pc.cast(pc.fill_null(features["is_position_jump"], False), pa.float64()),
        }
    )
    per_vessel = flags.group_by("mmsi").aggregate([("service", "max"), ("jump", "mean")])
    bad = pc.or_(
        pc.equal(per_vessel["service_max"], 1),
        pc.greater(per_vessel["jump_mean"], params.max_jump_share),
    )
    return per_vessel["mmsi"].filter(bad)


def _last_positions(features: pa.Table, params: StsParams) -> pa.Table:
    """Last trustworthy slow position of each vessel in each time bin."""
    flags = pc.fill_null(features["quality_flags"], 0)
    usable = pc.and_(
        pc.and_(
            pc.fill_null(pc.less_equal(features["sog"], params.max_sog_kn), False),
            pc.and_(pc.is_valid(features["latitude"]), pc.is_valid(features["longitude"])),
        ),
        pc.and_(
            pc.equal(pc.bit_wise_and(flags, _BAD_POSITION), 0),
            pc.invert(pc.fill_null(features["is_position_jump"], False)),
        ),
    )
    usable = pc.and_(
        usable, pc.invert(pc.is_in(features["mmsi"], excluded_vessels(features, params)))
    )
    # Only the columns used below: the filter copies them, on about half of the day's rows
    columns = ["mmsi", "ts_utc", "latitude", "longitude", "sog", "heading"]
    slow = features.select(columns).filter(usable)
    ts = pc.cast(slow["ts_utc"], pa.int64())
    table = pa.table(
        {
            "mmsi": slow["mmsi"],
            "bin": pc.divide(ts, params.bin_s * _US),
            "ts": ts,
            "lat": slow["latitude"],
            "lon": slow["longitude"],
            "sog": slow["sog"],
            "heading": pc.cast(slow["heading"], pa.float64()),
        }
    ).sort_by([("mmsi", "ascending"), ("bin", "ascending"), ("ts", "ascending")])
    return _last_of_group(table, ["mmsi", "bin"])


def _last_of_group(table: pa.Table, keys: list[str]) -> pa.Table:
    """Keep the last row of each run of equal ``keys`` (the table must be sorted on them)."""
    n = table.num_rows
    if n < 2:
        return table
    differs = None
    for key in keys:
        values = table[key].combine_chunks()
        change = pc.not_equal(values.slice(1), values.slice(0, n - 1))
        differs = change if differs is None else pc.or_(differs, change)
    return table.filter(pa.concat_arrays([differs, pa.array([True])]))


def grid_steps(lat_max: float, max_distance_m: float) -> tuple[float, float]:
    """Cell sides, in degrees, such that two positions within the distance are in adjacent cells.

    A degree of latitude has the same length everywhere, so only the longitude side depends on
    the northernmost position: sizing both on it let one aberrant position near the pole blow
    up every cell, and the per-cell self-join with it.

    Args:
        lat_max: Largest absolute latitude among the positions, in degrees (below 90).
        max_distance_m: Largest distance counted as close.

    Returns:
        The latitude side and the longitude side of a cell.
    """
    lat_step = math.degrees(max_distance_m / EARTH_RADIUS_M)
    return lat_step, lat_step / math.cos(math.radians(lat_max))


def _close_pairs(positions: pa.Table, params: StsParams) -> pa.Table:
    """Pairs (a < b) of vessels close in a bin, from two real positions close in time."""
    lat_max = min(80.0, pc.max(pc.abs(positions["lat"])).as_py())
    lat_step, lon_step = grid_steps(lat_max, params.max_distance_m)
    cx = pc.cast(pc.floor(pc.divide(positions["lon"], lon_step)), pa.int64())
    cy = pc.cast(pc.floor(pc.divide(positions["lat"], lat_step)), pa.int64())
    table = positions.append_column("cx", cx).append_column("cy", cy)
    pieces = []
    for dx, dy in ((0, 0), (1, -1), (1, 0), (1, 1), (0, 1)):  # half neighbourhood: each pair once
        right = pa.table(
            {
                "bin": table["bin"],
                "cx": pc.subtract(table["cx"], dx),
                "cy": pc.subtract(table["cy"], dy),
                **{f"b_{name}": table[name] for name in _PAIRED},
            }
        )
        joined = table.join(right, keys=["bin", "cx", "cy"], join_type="inner")
        if (dx, dy) == (0, 0):
            keep = pc.less(joined["mmsi"], joined["b_mmsi"])
        else:
            keep = pc.not_equal(joined["mmsi"], joined["b_mmsi"])
        pieces.append(_within(joined.filter(keep), params))
    return _oriented(pa.concat_tables(pieces))


def _within(joined: pa.Table, params: StsParams) -> pa.Table:
    """Keep the joined rows close in space and whose two positions are close in time."""
    distance = haversine_m(joined["lat"], joined["lon"], joined["b_lat"], joined["b_lon"])
    lag = pc.abs(pc.subtract(joined["ts"], joined["b_ts"]))
    keep = pc.and_(
        pc.less_equal(distance, params.max_distance_m), pc.less_equal(lag, params.max_sync_s * _US)
    )
    return joined.append_column("distance", distance).filter(keep)


def _oriented(pairs: pa.Table) -> pa.Table:
    """Name the vessel with the lower MMSI ``a`` on every row, its partner ``b``."""
    swap = pc.greater(pairs["mmsi"], pairs["b_mmsi"])
    out = {"bin": pairs["bin"], "distance": pairs["distance"]}
    for name in _PAIRED:
        out[f"a_{name}"] = pc.if_else(swap, pairs[f"b_{name}"], pairs[name])
        out[f"b_{name}"] = pc.if_else(swap, pairs[name], pairs[f"b_{name}"])
    return pa.table(out)


def _runs(pairs: pa.Table, params: StsParams) -> pa.Table:
    """Aggregate the consecutive close bins of each pair into runs, with their kinematics."""
    pairs = _with_kinematics(pairs, params).sort_by(
        [("a_mmsi", "ascending"), ("b_mmsi", "ascending"), ("bin", "ascending")]
    )
    n = pairs.num_rows
    a, b, bins = (pairs[k].combine_chunks() for k in ("a_mmsi", "b_mmsi", "bin"))
    new_pair = pc.or_(
        pc.not_equal(a.slice(1), a.slice(0, n - 1)), pc.not_equal(b.slice(1), b.slice(0, n - 1))
    )
    far = pc.greater(pc.subtract(bins.slice(1), bins.slice(0, n - 1)), params.max_missing_bins + 1)
    boundary = pa.concat_arrays([pa.array([True]), pc.or_(new_pair, far)])
    run = pc.cumulative_sum(pc.cast(boundary, pa.int64()))
    return (
        pairs.append_column("run", run)
        .group_by("run")
        .aggregate(
            [
                ("a_mmsi", "min"), ("b_mmsi", "min"), ("bin", "min"), ("bin", "max"),
                ("bin", "count"), ("distance", "min"), ("distance", "mean"),
                ("distance", "stddev"), ("mid_lat", "mean"), ("mid_lon", "mean"),
                ("top_sog", "max"), ("aligned", "sum"), ("aligned", "count"),
                ("rel_sin", "mean"), ("rel_cos", "mean"), ("rel_sin", "count"),
            ]
        )
    )  # fmt: skip


def _with_kinematics(pairs: pa.Table, params: StsParams) -> pa.Table:
    """Per pair and bin: midpoint, top speed, heading alignment, bearing of b from a's bow."""
    ha, hb = pairs["a_heading"], pairs["b_heading"]
    diff = pc.abs(pc.subtract(ha, hb))  # headings are in [0, 360)
    diff = pc.min_element_wise(diff, pc.subtract(360.0, diff))  # [0, 180]
    off_axis = pc.min_element_wise(diff, pc.subtract(180.0, diff))  # parallel or antiparallel
    aligned = pc.cast(pc.less_equal(off_axis, params.max_heading_diff_deg), pa.int64())
    bearing = _bearing_deg(pairs["a_lat"], pairs["a_lon"], pairs["b_lat"], pairs["b_lon"])
    # Always in a's frame: mixing in b's frame would turn by 180 degrees with antiparallel ships
    radians = pc.multiply(pc.subtract(bearing, ha), math.pi / 180.0)
    return (
        pairs.append_column("aligned", aligned)
        .append_column("rel_sin", pc.sin(radians))
        .append_column("rel_cos", pc.cos(radians))
        .append_column("mid_lat", pc.divide(pc.add(pairs["a_lat"], pairs["b_lat"]), 2.0))
        .append_column("mid_lon", pc.divide(pc.add(pairs["a_lon"], pairs["b_lon"]), 2.0))
        .append_column("top_sog", pc.max_element_wise(pairs["a_sog"], pairs["b_sog"]))
    )


def _bearing_deg(lat1: pa.Array, lon1: pa.Array, lat2: pa.Array, lon2: pa.Array) -> pa.Array:
    """Initial bearing from point 1 to point 2, in degrees clockwise from north."""
    to_rad = math.pi / 180.0
    p1, p2 = pc.multiply(lat1, to_rad), pc.multiply(lat2, to_rad)
    dl = pc.multiply(pc.subtract(lon2, lon1), to_rad)
    y = pc.multiply(pc.sin(dl), pc.cos(p2))
    x = pc.subtract(
        pc.multiply(pc.cos(p1), pc.sin(p2)),
        pc.multiply(pc.multiply(pc.sin(p1), pc.cos(p2)), pc.cos(dl)),
    )
    return pc.multiply(pc.atan2(y, x), 180.0 / math.pi)


def _moving_together(runs: pa.Table, params: StsParams) -> pa.Table:
    """Keep the runs long enough whose distance, headings and bearing say: moored together."""
    duration = pc.multiply(pc.add(pc.subtract(runs["bin_max"], runs["bin_min"]), 1), params.bin_s)
    checked = runs["aligned_count"]
    aligned_share = pc.divide(
        pc.cast(runs["aligned_sum"], pa.float64()), pc.max_element_wise(checked, 1)
    )
    resultant = pc.sqrt(
        pc.add(pc.power(runs["rel_sin_mean"], 2), pc.power(runs["rel_cos_mean"], 2))
    )
    resultant = pc.max_element_wise(pc.min_element_wise(resultant, 1.0), 1e-12)
    bearing_std = pc.multiply(pc.sqrt(pc.multiply(pc.ln(resultant), -2.0)), 180.0 / math.pi)
    runs = (
        runs.append_column("duration", duration)
        .append_column(
            "aligned_share",
            pc.if_else(pc.greater(checked, 0), aligned_share, pa.scalar(None, pa.float64())),
        )
        .append_column(
            "bearing_std",
            pc.if_else(
                pc.greater(runs["rel_sin_count"], 0), bearing_std, pa.scalar(None, pa.float64())
            ),
        )
    )
    keep = pc.and_(
        pc.and_(
            pc.greater_equal(duration, params.min_duration_s), pc.greater(runs["bin_count"], 1)
        ),
        pc.and_(
            pc.less_equal(pc.fill_null(runs["distance_stddev"], 0.0), params.max_distance_std_m),
            pc.and_(
                pc.fill_null(
                    pc.greater_equal(runs["aligned_share"], params.min_aligned_share), True
                ),
                pc.fill_null(pc.less_equal(runs["bearing_std"], params.max_bearing_std_deg), True),
            ),
        ),
    )
    return runs.filter(keep)


def _events(runs: pa.Table, params: StsParams) -> pa.Table:
    """Event rows (STS_SCHEMA) of the runs kept; the assessed columns stay null."""
    m = runs.num_rows
    start_ts = pc.cast(pc.multiply(runs["bin_min"], params.bin_s * _US), _UTC)
    end_ts = pc.cast(pc.multiply(pc.add(runs["bin_max"], 1), params.bin_s * _US), _UTC)
    ids = [
        _event_id("sts", a, b, start.isoformat())
        for a, b, start in zip(
            runs["a_mmsi_min"].to_pylist(),
            runs["b_mmsi_min"].to_pylist(),
            start_ts.to_pylist(),
            strict=True,
        )
    ]
    columns = {
        "event_id": pa.array(ids, pa.string()),
        "mmsi_a": runs["a_mmsi_min"],
        "mmsi_b": runs["b_mmsi_min"],
        "start_ts": start_ts,
        "end_ts": end_ts,
        "duration_s": runs["duration"],
        "n_bins": runs["bin_count"],
        "min_distance_m": runs["distance_min"],
        "mean_distance_m": runs["distance_mean"],
        "distance_std_m": runs["distance_stddev"],
        "heading_checked_bins": runs["aligned_count"],
        "heading_aligned_share": runs["aligned_share"],
        "bearing_std_deg": runs["bearing_std"],
        "mean_latitude": runs["mid_lat_mean"],
        "mean_longitude": runs["mid_lon_mean"],
        "max_sog_kn": runs["top_sog_max"],
        **{name: pa.nulls(m, STS_SCHEMA.field(name).type) for name in _ASSESSED},
        **_provenance(DETECTOR, _parameters(params), m, version=DETECTOR_VERSION),
    }
    arrays = [pc.cast(columns[f.name], f.type) for f in STS_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=STS_SCHEMA).sort_by("start_ts")


def _parameters(params: StsParams) -> dict:
    """Parameters recorded with every event, to reproduce it."""
    values = asdict(params)
    values["service_ship_types"] = list(params.service_ship_types)
    return values


@dataclass
class _Vessel:
    """What the assessment needs of one vessel of the day.

    Attributes:
        moored_bins: Time bins in which the vessel declared "Moored".
        length: Largest declared length, None if never declared.
        draughts: Draught readings where the value changed, in time order (a reading carries
            the value until the next change).
        last_draught_ts: Time of the last draught reading of the day.
        gaps: AIS gaps (start, end) of the vessel.
    """

    moored_bins: set[int] = field(default_factory=set)
    length: float | None = None
    draughts: list[tuple[datetime, float]] = field(default_factory=list)
    last_draught_ts: datetime | None = None
    gaps: list[tuple[datetime, datetime]] = field(default_factory=list)


def assess(
    candidates: pa.Table,
    features: pa.Table,
    *,
    ports: set[tuple[int, int]],
    port_cell_deg: float,
    params: StsParams,
) -> pa.Table:
    """Context, evidence and score of each candidate (layers 3 to 5); none is deleted.

    Args:
        candidates: Output of ``detect``.
        features: Gold features of the day, with at least ASSESS_COLUMNS.
        ports: Port cells (see ``events.port_cells``).
        port_cell_deg: Cell size of ``ports``.
        params: Thresholds.

    Returns:
        The candidates with the assessed columns filled.
    """
    if candidates.num_rows == 0:
        return candidates
    involved = pa.concat_arrays(
        [candidates["mmsi_a"].combine_chunks(), candidates["mmsi_b"].combine_chunks()]
    )
    vessels = _vessels(features, pc.unique(involved), params)
    values: dict[str, list] = {name: [] for name in _ASSESSED}
    for row in candidates.to_pylist():
        assessed = _assess_one(row, vessels, ports, port_cell_deg, params)
        for name in _ASSESSED:
            values[name].append(assessed[name])
    table = candidates
    for name in _ASSESSED:
        field = STS_SCHEMA.field(name)
        index = table.schema.get_field_index(name)
        table = table.set_column(index, field, pa.array(values[name], field.type))
    return table


def _vessels(features: pa.Table, mmsis: pa.Array, params: StsParams) -> dict[int, _Vessel]:
    """Moored bins, length, draught changes and AIS gaps of the vessels of the candidates.

    Reduced with Arrow first: the vessels of a day's candidates send millions of messages.
    """
    rows = features.select(ASSESS_COLUMNS).filter(pc.is_in(features["mmsi"], value_set=mmsis))
    vessels: dict[int, _Vessel] = {}
    moored = rows.filter(pc.fill_null(pc.equal(rows["nav_status"], "Moored"), False))
    bins = pc.divide(pc.cast(moored["ts_utc"], pa.int64()), params.bin_s * _US)
    per_bin = (
        pa.table({"mmsi": moored["mmsi"], "bin": bins}).group_by(["mmsi", "bin"]).aggregate([])
    )
    for mmsi, n in zip(per_bin["mmsi"].to_pylist(), per_bin["bin"].to_pylist(), strict=True):
        vessels.setdefault(mmsi, _Vessel()).moored_bins.add(n)
    lengths = rows.group_by("mmsi").aggregate([("length", "max")])
    for mmsi, length in zip(
        lengths["mmsi"].to_pylist(), lengths["length_max"].to_pylist(), strict=True
    ):
        vessels.setdefault(mmsi, _Vessel()).length = length
    _add_draughts(rows, vessels)
    gaps = rows.filter(pc.fill_null(rows["is_ais_gap"], False))
    for row in gaps.select(["mmsi", "prev_ts_utc", "ts_utc"]).to_pylist():
        if row["prev_ts_utc"] is not None:
            vessels.setdefault(row["mmsi"], _Vessel()).gaps.append(
                (row["prev_ts_utc"], row["ts_utc"])
            )
    return vessels


def _add_draughts(rows: pa.Table, vessels: dict[int, _Vessel]) -> None:
    """Record, per vessel, the draught readings where the value changed and the last reading."""
    readings = rows.select(["mmsi", "ts_utc", "draught"]).filter(pc.is_valid(rows["draught"]))
    readings = readings.sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
    n = readings.num_rows
    if n == 0:
        return
    mmsi, draught = readings["mmsi"].combine_chunks(), readings["draught"].combine_chunks()
    changed = pc.or_(
        pc.not_equal(mmsi.slice(1), mmsi.slice(0, n - 1)),
        pc.not_equal(draught.slice(1), draught.slice(0, n - 1)),
    )
    first = pa.concat_arrays([pa.array([True]), changed])
    for row in readings.filter(first).to_pylist():
        vessels.setdefault(row["mmsi"], _Vessel()).draughts.append((row["ts_utc"], row["draught"]))
    last = readings.group_by("mmsi").aggregate([("ts_utc", "max")])
    for mmsi_value, ts in zip(
        last["mmsi"].to_pylist(), last["ts_utc_max"].to_pylist(), strict=True
    ):
        vessels.setdefault(mmsi_value, _Vessel()).last_draught_ts = ts


def _assess_one(
    row: dict,
    vessels: dict[int, _Vessel],
    ports: set[tuple[int, int]],
    port_cell_deg: float,
    params: StsParams,
) -> dict:
    """Assessed columns of one candidate."""
    a, b = vessels.get(row["mmsi_a"], _Vessel()), vessels.get(row["mmsi_b"], _Vessel())
    start, end = row["start_ts"], row["end_ts"]
    first = int(start.timestamp()) // params.bin_s
    bins = range(first, int(end.timestamp()) // params.bin_s)
    moored = sum(1 for n in bins if n in a.moored_bins or n in b.moored_bins) / max(len(bins), 1)
    i = math.floor(row["mean_latitude"] / port_cell_deg)
    j = math.floor(row["mean_longitude"] / port_cell_deg)
    in_port = any((i + di, j + dj) in ports for di in (-1, 0, 1) for dj in (-1, 0, 1))
    window = timedelta(seconds=params.dark_window_s)
    dark = any(
        gap_start < end + window and gap_end > start - window
        for gap_start, gap_end in a.gaps + b.gaps
    )
    reason = "declared_moored" if moored > params.max_moored_share else None
    reason = reason or ("port_area" if in_port else None)
    assessed = {
        "category": _category(a.length, b.length, row["duration_s"], params),
        "stationary_share": moored,
        "in_port_area": in_port,
        "draught_change_a_m": _draught_change(a, start, end),
        "draught_change_b_m": _draught_change(b, start, end),
        "dark_nearby": dark,
        "excluded": reason is not None,
        "exclusion_reason": reason,
    }
    assessed["score"] = score({**row, **assessed}, params)
    return assessed


def _category(
    length_a: float | None, length_b: float | None, duration_s: int, params: StsParams
) -> str:
    """``bunkering`` for a small vessel alongside a much larger one for a few hours."""
    if length_a is None or length_b is None:
        return "sts"
    small, large = sorted((length_a, length_b))
    bunkering = (
        small <= params.bunker_max_length_m
        and large >= 2 * small
        and duration_s <= params.bunker_max_duration_s
    )
    return "bunkering" if bunkering else "sts"


def _draught_change(vessel: _Vessel, start: datetime, end: datetime) -> float | None:
    """Draught at the last reading of the day minus the draught before the event.

    Args:
        vessel: The vessel's draught changes.
        start: Start of the event.
        end: End of the event.

    Returns:
        The change in metres, None without a reading both before the event and after it.
    """
    before = [value for ts, value in vessel.draughts if ts < start]
    if not before or vessel.last_draught_ts is None or vessel.last_draught_ts <= end:
        return None
    return round(vessel.draughts[-1][1] - before[-1], 2)


def score(row: dict, params: StsParams) -> float:
    """Weighted score in [0, 1] of an assessed candidate (the event, not the vessels' risk).

    Every candidate passed the kinematic test: it starts at 0.4. Headings checked, a long
    duration (12 h and more), opposite draught changes (the strongest sign of a transfer) and
    AIS gaps around the event add to it; a port area or a declared mooring take from it.

    Args:
        row: Candidate with the detected and assessed columns.
        params: Thresholds.

    Returns:
        The score, rounded to three decimals.
    """
    value = 0.4
    if (row["heading_checked_bins"] or 0) >= 3:
        value += 0.15
    long_s = 12 * 3600
    span = max(long_s - params.min_duration_s, 1)
    value += 0.15 * min(max((row["duration_s"] - params.min_duration_s) / span, 0.0), 1.0)
    changes = [c for c in (row["draught_change_a_m"], row["draught_change_b_m"]) if c is not None]
    big = [c for c in changes if abs(c) >= params.draught_change_m]
    if len(big) == 2 and big[0] * big[1] < 0:
        value += 0.2
    elif big:
        value += 0.1
    if row["dark_nearby"]:
        value += 0.1
    if row["in_port_area"]:
        value -= 0.2
    if row["stationary_share"] > params.max_moored_share:
        value -= 0.2
    return round(min(max(value, 0.0), 1.0), 3)
