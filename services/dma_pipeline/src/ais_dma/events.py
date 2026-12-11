"""Event layer: AIS gaps, STS candidates and identity events, detected from one day of data.

These are behavioural *indicators* with their parameters and limits, never conclusions: a gap
may be a coverage hole, proximity of two slow vessels is not a cargo transfer (ports and
anchorages are full of them), and a name change may be a typing error or a legitimate
renaming. Every event keeps its detector, version, parameters and source so that it can be
reproduced and reviewed by a person.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import date

import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma import silver
from services.dma_pipeline.src.ais_dma.gold import (
    EARTH_RADIUS_M,
    haversine_m,
    mmsi_ranges,
    rows_in_mmsi_range,
)

DETECTOR_VERSION = "2"
STATIONARY_STATUSES = ("Moored", "At anchor")
SOURCE = "dma_ais"
IDENTITY_FIELDS = ("name", "callsign", "imo", "ship_type")
_UTC = pa.timestamp("us", tz="UTC")
_PROVENANCE = [
    ("detector", pa.string()),
    ("detector_version", pa.string()),
    ("parameters", pa.string()),
    ("source", pa.string()),
]

DARK_SCHEMA = pa.schema(
    [
        ("event_id", pa.string()),
        ("mmsi", pa.int64()),
        ("gap_start_ts", _UTC),
        ("gap_end_ts", _UTC),
        ("duration_s", pa.float64()),
        ("start_latitude", pa.float64()),
        ("start_longitude", pa.float64()),
        ("end_latitude", pa.float64()),
        ("end_longitude", pa.float64()),
        ("distance_m", pa.float64()),
        ("implied_speed_kn", pa.float64()),
        ("spans_day_boundary", pa.bool_()),
        *_PROVENANCE,
    ]
)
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
        ("mean_latitude", pa.float64()),
        ("mean_longitude", pa.float64()),
        ("max_sog_kn", pa.float64()),
        ("stationary_share", pa.float64()),
        ("in_port_area", pa.bool_()),
        ("excluded", pa.bool_()),
        ("exclusion_reason", pa.string()),
        *_PROVENANCE,
    ]
)
IDENTITY_SCHEMA = pa.schema(
    [
        ("event_id", pa.string()),
        ("mmsi", pa.int64()),
        ("event_type", pa.string()),
        ("field", pa.string()),
        ("old_value", pa.string()),
        ("new_value", pa.string()),
        ("observed_day", pa.date32()),
        ("details", pa.string()),
        *_PROVENANCE,
    ]
)
IDENTITY_STATE_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("name", pa.string()),
        ("callsign", pa.string()),
        ("imo", pa.int64()),
        ("ship_type", pa.string()),
        ("last_seen_day", pa.date32()),
    ]
)


def _event_id(*parts: object) -> str:
    """Deterministic identifier: the same event detected twice gets the same id."""
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:20]  # noqa: S324


def _provenance(detector: str, parameters: dict, n: int) -> dict[str, pa.Array]:
    return {
        "detector": pa.repeat(detector, n),
        "detector_version": pa.repeat(DETECTOR_VERSION, n),
        "parameters": pa.repeat(json.dumps(parameters, sort_keys=True), n),
        "source": pa.repeat(SOURCE, n),
    }


def dark_events(features: pa.Table, gap_threshold_s: int) -> pa.Table:
    """AIS gaps: a vessel silent for at least the threshold between two of its messages.

    The event is attributed to the day of the message that ends the gap. A gap may reflect
    receiver coverage rather than vessel behaviour; it is an indicator to review.

    Args:
        features: Gold features of the day (with the ``prev_*`` columns).
        gap_threshold_s: Threshold already used to set ``is_ais_gap``.

    Returns:
        One row per gap, with DARK_SCHEMA.
    """
    gaps = features.filter(features["is_ais_gap"])
    n = gaps.num_rows
    if n == 0:
        return DARK_SCHEMA.empty_table()
    start, end = gaps["prev_ts_utc"], gaps["ts_utc"]
    ids = [
        _event_id("ais_gap", m, s.isoformat(), e.isoformat())
        for m, s, e in zip(
            gaps["mmsi"].to_pylist(), start.to_pylist(), end.to_pylist(), strict=True
        )
    ]
    columns = {
        "event_id": pa.array(ids, pa.string()),
        "mmsi": gaps["mmsi"],
        "gap_start_ts": start,
        "gap_end_ts": end,
        "duration_s": gaps["dt_prev_s"],
        "start_latitude": gaps["prev_latitude"],
        "start_longitude": gaps["prev_longitude"],
        "end_latitude": gaps["latitude"],
        "end_longitude": gaps["longitude"],
        "distance_m": gaps["distance_prev_m"],
        "implied_speed_kn": gaps["calculated_speed_kn"],
        "spans_day_boundary": pc.not_equal(
            pc.floor_temporal(start, unit="day"), pc.floor_temporal(end, unit="day")
        ),
        **_provenance("ais_gap", {"gap_threshold_s": gap_threshold_s}, n),
    }
    arrays = [pc.cast(columns[f.name], f.type) for f in DARK_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=DARK_SCHEMA).sort_by("gap_start_ts")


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


def _grid_steps(lat_max: float, max_distance_m: float) -> tuple[float, float]:
    """Cell sides, in degrees, such that two positions within the distance are in adjacent cells.

    A degree of latitude has the same length everywhere, so only the longitude side depends on
    the northernmost position. Sizing both sides on it let one aberrant position near the pole
    blow up every cell, and the per-cell self-join with it (2025-05-08: past the worker memory).

    Args:
        lat_max: Largest absolute latitude among the positions, in degrees (below 90).
        max_distance_m: Largest distance counted as close.

    Returns:
        The latitude side and the longitude side of a cell.
    """
    lat_step = math.degrees(max_distance_m / EARTH_RADIUS_M)
    return lat_step, lat_step / math.cos(math.radians(lat_max))


def sts_candidates(
    features: pa.Table,
    *,
    bin_s: int = 600,
    max_distance_m: float = 500.0,
    max_sog_kn: float = 3.0,
    min_duration_s: int = 3600,
    max_missing_bins: int = 1,
) -> pa.Table:
    """Pairs of slow vessels staying close together for a sustained period.

    Each vessel is reduced to its last message of every time bin; two vessels are close in a
    bin when both are slow and within ``max_distance_m``. A run of consecutive close bins (up
    to ``max_missing_bins`` missing in a row) lasting at least ``min_duration_s`` is a
    candidate. A candidate is a *potential* event: it does not prove a transfer, and it also
    matches vessels at anchor, in port or in a queue. A pair spanning midnight is split in two.

    Args:
        features: Gold features of the day.
        bin_s: Time resolution in seconds.
        max_distance_m: Largest distance counted as close.
        max_sog_kn: Largest speed over ground counted as slow.
        min_duration_s: Shortest sustained proximity reported.
        max_missing_bins: Consecutive bins without a close observation tolerated in a run.

    Returns:
        One row per candidate, with STS_SCHEMA.
    """
    params = {
        "bin_s": bin_s,
        "max_distance_m": max_distance_m,
        "max_sog_kn": max_sog_kn,
        "min_duration_s": min_duration_s,
        "max_missing_bins": max_missing_bins,
    }
    usable = pc.and_(
        pc.fill_null(pc.less_equal(features["sog"], max_sog_kn), False),
        pc.and_(pc.is_valid(features["latitude"]), pc.is_valid(features["longitude"])),
    )
    # Only the columns the detector reads: the filter copies them, on half of the day's rows
    slow = features.select(["mmsi", "ts_utc", "latitude", "longitude", "sog"]).filter(usable)
    if slow.num_rows < 2:
        return STS_SCHEMA.empty_table()

    bins = pc.divide(pc.cast(slow["ts_utc"], pa.int64()), bin_s * 1_000_000)
    table = pa.table(
        {
            "mmsi": slow["mmsi"],
            "bin": bins,
            "ts": slow["ts_utc"],
            "lat": slow["latitude"],
            "lon": slow["longitude"],
            "sog": slow["sog"],
        }
    ).sort_by([("mmsi", "ascending"), ("bin", "ascending"), ("ts", "ascending")])
    table = _last_of_group(table, ["mmsi", "bin"])

    lat_max = min(80.0, pc.max(pc.abs(table["lat"])).as_py())
    lat_step, lon_step = _grid_steps(lat_max, max_distance_m)
    cx = pc.cast(pc.floor(pc.divide(table["lon"], lon_step)), pa.int64())
    cy = pc.cast(pc.floor(pc.divide(table["lat"], lat_step)), pa.int64())
    table = table.append_column("cx", cx).append_column("cy", cy)

    pieces = []
    for dx, dy in ((0, 0), (1, -1), (1, 0), (1, 1), (0, 1)):  # half neighbourhood: each pair once
        right = pa.table(
            {
                "bin": table["bin"],
                "cx": pc.subtract(table["cx"], dx),
                "cy": pc.subtract(table["cy"], dy),
                "b_mmsi": table["mmsi"],
                "b_lat": table["lat"],
                "b_lon": table["lon"],
                "b_sog": table["sog"],
            }
        )
        joined = table.join(right, keys=["bin", "cx", "cy"], join_type="inner")
        order = pc.less(joined["mmsi"], joined["b_mmsi"]) if (dx, dy) == (0, 0) else None
        keep = order if order is not None else pc.not_equal(joined["mmsi"], joined["b_mmsi"])
        pieces.append(joined.filter(keep))
    pairs = pa.concat_tables(pieces)
    if pairs.num_rows == 0:
        return STS_SCHEMA.empty_table()
    distance = haversine_m(pairs["lat"], pairs["lon"], pairs["b_lat"], pairs["b_lon"])
    pairs = pairs.append_column("distance", distance).filter(
        pc.less_equal(distance, max_distance_m)
    )
    if pairs.num_rows == 0:
        return STS_SCHEMA.empty_table()
    pairs = pa.table(
        {
            "a": pc.min_element_wise(pairs["mmsi"], pairs["b_mmsi"]),
            "b": pc.max_element_wise(pairs["mmsi"], pairs["b_mmsi"]),
            "bin": pairs["bin"],
            "distance": pairs["distance"],
            # Midpoint of the two vessels: which one is on the left of the join depends on
            # the grid, so the position of either alone would move with the cell size
            "lat": pc.divide(pc.add(pairs["lat"], pairs["b_lat"]), 2.0),
            "lon": pc.divide(pc.add(pairs["lon"], pairs["b_lon"]), 2.0),
            "sog": pc.max_element_wise(pairs["sog"], pairs["b_sog"]),
        }
    ).sort_by([("a", "ascending"), ("b", "ascending"), ("bin", "ascending")])

    n = pairs.num_rows
    a, b, bin_col = (pairs[k].combine_chunks() for k in ("a", "b", "bin"))
    new_pair = pc.or_(
        pc.not_equal(a.slice(1), a.slice(0, n - 1)), pc.not_equal(b.slice(1), b.slice(0, n - 1))
    )
    far = pc.greater(pc.subtract(bin_col.slice(1), bin_col.slice(0, n - 1)), max_missing_bins + 1)
    boundary = pa.concat_arrays([pa.array([True]), pc.or_(new_pair, far)])
    run = pc.cumulative_sum(pc.cast(boundary, pa.int64()))
    runs = (
        pairs.append_column("run", run)
        .group_by("run")
        .aggregate(
            [
                ("a", "min"),
                ("b", "min"),
                ("bin", "min"),
                ("bin", "max"),
                ("bin", "count"),
                ("distance", "min"),
                ("distance", "mean"),
                ("lat", "mean"),
                ("lon", "mean"),
                ("sog", "max"),
            ]
        )
    )
    span = pc.multiply(pc.add(pc.subtract(runs["bin_max"], runs["bin_min"]), 1), bin_s)
    runs = runs.append_column("duration", span)
    runs = runs.filter(
        pc.and_(pc.greater_equal(span, min_duration_s), pc.greater(runs["bin_count"], 1))
    )
    m = runs.num_rows
    if m == 0:
        return STS_SCHEMA.empty_table()
    start_us = pc.multiply(runs["bin_min"], bin_s * 1_000_000)
    end_us = pc.multiply(pc.add(runs["bin_max"], 1), bin_s * 1_000_000)
    start_ts, end_ts = pc.cast(start_us, _UTC), pc.cast(end_us, _UTC)
    ids = [
        _event_id("sts", x, y, s.isoformat())
        for x, y, s in zip(
            runs["a_min"].to_pylist(),
            runs["b_min"].to_pylist(),
            start_ts.to_pylist(),
            strict=True,
        )
    ]
    columns = {
        "event_id": pa.array(ids, pa.string()),
        "mmsi_a": runs["a_min"],
        "mmsi_b": runs["b_min"],
        "start_ts": start_ts,
        "end_ts": end_ts,
        "duration_s": runs["duration"],
        "n_bins": runs["bin_count"],
        "min_distance_m": runs["distance_min"],
        "mean_distance_m": runs["distance_mean"],
        "mean_latitude": runs["lat_mean"],
        "mean_longitude": runs["lon_mean"],
        "max_sog_kn": runs["sog_max"],
        "stationary_share": pa.nulls(m, pa.float64()),
        "in_port_area": pa.nulls(m, pa.bool_()),
        "excluded": pa.repeat(False, m),
        "exclusion_reason": pa.nulls(m, pa.string()),
        **_provenance("sts_candidate", params, m),
    }
    arrays = [pc.cast(columns[f.name], f.type) for f in STS_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=STS_SCHEMA).sort_by("start_ts")


def port_cells(features: pa.Table, cell_deg: float, min_vessels: int) -> set[tuple[int, int]]:
    """Grid cells where at least ``min_vessels`` distinct vessels declared "Moored" that day.

    No port list covers the Danish waters in the repository, so port areas are taken from the
    AIS itself: a quay is where several vessels report being moored.

    Args:
        features: Gold rows with mmsi, latitude, longitude and nav_status.
        cell_deg: Cell size in degrees (0.01 is about 1 km).
        min_vessels: Distinct moored vessels needed to call a cell a port area.

    Returns:
        The (row, column) indices of the port cells.
    """
    moored = features.filter(pc.fill_null(pc.equal(features["nav_status"], "Moored"), False))
    if moored.num_rows == 0:
        return set()
    cells = (
        pa.table(
            {
                "i": pc.cast(pc.floor(pc.divide(moored["latitude"], cell_deg)), pa.int64()),
                "j": pc.cast(pc.floor(pc.divide(moored["longitude"], cell_deg)), pa.int64()),
                "mmsi": moored["mmsi"],
            }
        )
        .group_by(["i", "j"])
        .aggregate([("mmsi", "count_distinct")])
    )
    busy = cells.filter(pc.greater_equal(cells["mmsi_count_distinct"], min_vessels))
    return set(zip(busy["i"].to_pylist(), busy["j"].to_pylist(), strict=True))


def _stationary_bins(features: pa.Table, bin_s: int) -> set[tuple[int, int]]:
    """(mmsi, bin) where the vessel declared itself moored or at anchor."""
    flag = pc.is_in(features["nav_status"], value_set=pa.array(list(STATIONARY_STATUSES)))
    rows = features.filter(pc.fill_null(flag, False))
    bins = pc.divide(pc.cast(rows["ts_utc"], pa.int64()), bin_s * 1_000_000)
    return set(zip(rows["mmsi"].to_pylist(), bins.to_pylist(), strict=True))


def classify_sts(
    candidates: pa.Table,
    features: pa.Table,
    *,
    bin_s: int,
    max_stationary_share: float,
    ports: set[tuple[int, int]],
    cell_deg: float,
) -> pa.Table:
    """Mark the candidates explained by a declared stop or a port area (kept, never deleted).

    ``stationary_share`` is the share of the candidate's time bins in which either vessel
    declared "Moored" or "At anchor"; ``in_port_area`` tells whether the mean position is in or
    next to a port cell. A declared status can be false: both values are kept so a reviewer
    can still look at an excluded candidate.

    Args:
        candidates: Output of ``sts_candidates``.
        features: Gold rows of the day (mmsi, ts_utc, nav_status).
        bin_s: Bin size used by the detector.
        max_stationary_share: Share above which the candidate is excluded.
        ports: Output of ``port_cells``.
        cell_deg: Cell size of ``ports``.

    Returns:
        The candidates with ``stationary_share``, ``in_port_area``, ``excluded`` and
        ``exclusion_reason`` filled.
    """
    if candidates.num_rows == 0:
        return candidates
    stationary = _stationary_bins(features, bin_s)
    shares, in_port, excluded, reasons = [], [], [], []
    for row in candidates.to_pylist():
        first = int(row["start_ts"].timestamp()) // bin_s
        last = int(row["end_ts"].timestamp()) // bin_s - 1
        bins = range(first, last + 1)
        hits = sum(
            1 for b in bins if (row["mmsi_a"], b) in stationary or (row["mmsi_b"], b) in stationary
        )
        share = hits / len(bins) if len(bins) else 0.0
        i = math.floor(row["mean_latitude"] / cell_deg)
        j = math.floor(row["mean_longitude"] / cell_deg)
        port = any((i + di, j + dj) in ports for di in (-1, 0, 1) for dj in (-1, 0, 1))
        reason = None
        if share > max_stationary_share:
            reason = "declared_moored_or_at_anchor"
        elif port:
            reason = "port_area"
        shares.append(share)
        in_port.append(port)
        excluded.append(reason is not None)
        reasons.append(reason)
    table = candidates
    for name, values in (("stationary_share", shares), ("in_port_area", in_port),
                         ("excluded", excluded), ("exclusion_reason", reasons)):  # fmt: skip
        index = table.schema.get_field_index(name)
        table = table.set_column(index, name, pa.array(values, table.schema.field(name).type))
    return table


def identity_day(
    silver_rows: pa.Table, mobile_types: tuple[str, ...], max_rows: int = 1_000_000
) -> pa.Table:
    """Per-vessel identity observed during the day (last value and number of distinct values).

    The identity of a vessel only depends on its own messages, so the day is computed by
    contiguous MMSI ranges: filtering then sorting the whole day at once copied it twice with
    its text columns, 3.8 GB on 2025-05-08 (13.4 M rows), past the Airflow worker.

    Args:
        silver_rows: Silver columns mmsi, ts_utc, name, callsign, imo, ship_type, mobile_type
            and quality_flags.
        mobile_types: Accepted "Type of mobile" values.
        max_rows: Rows computed together, at most (one vessel is never split).

    Returns:
        One row per MMSI: ``last_<field>`` and ``n_<field>s`` for each identity field.
    """
    if silver_rows.num_rows <= max_rows:
        return _identity_of(silver_rows, mobile_types)
    parts = [
        _identity_of(rows_in_mmsi_range(silver_rows, first, last), mobile_types)
        for first, last in mmsi_ranges(pc.drop_null(silver_rows["mmsi"]), max_rows)
    ]
    parts = [part for part in parts if part.num_rows]
    return pa.concat_tables(parts) if parts else _identity_of(silver_rows.slice(0, 0), mobile_types)


def _identity_of(silver_rows: pa.Table, mobile_types: tuple[str, ...]) -> pa.Table:
    """Identity of a set of vessels in one pass (see ``identity_day``).

    Args:
        silver_rows: Silver identity columns of the vessels, every message of each.
        mobile_types: Accepted "Type of mobile" values.

    Returns:
        One row per MMSI, sorted by MMSI.
    """
    wanted = pc.is_in(silver_rows["mobile_type"], value_set=pa.array(list(mobile_types)))
    valid_mmsi = pc.equal(
        pc.bit_wise_and(silver_rows["quality_flags"], silver.FLAG_MMSI_INVALID), 0
    )
    rows = silver_rows.filter(pc.and_(pc.fill_null(wanted, False), valid_mmsi))
    rows = rows.sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
    columns = ["mmsi", "last_name", "last_callsign", "last_imo", "last_ship_type"]
    columns += ["n_names", "n_callsigns", "n_imos", "n_ship_types"]
    if rows.num_rows == 0:
        return pa.table({c: [] for c in columns})
    last = pc.ScalarAggregateOptions(skip_nulls=True)
    distinct = pc.CountOptions(mode="only_valid")
    agg = rows.group_by("mmsi", use_threads=False).aggregate(
        [(f, "last", last) for f in IDENTITY_FIELDS]
        + [(f, "count_distinct", distinct) for f in IDENTITY_FIELDS]
    )
    out = {
        "mmsi": agg["mmsi"],
        "last_name": agg["name_last"],
        "last_callsign": agg["callsign_last"],
        "last_imo": agg["imo_last"],
        "last_ship_type": agg["ship_type_last"],
        "n_names": agg["name_count_distinct"],
        "n_callsigns": agg["callsign_count_distinct"],
        "n_imos": agg["imo_count_distinct"],
        "n_ship_types": agg["ship_type_count_distinct"],
    }
    return pa.table(out).sort_by("mmsi")


def _norm(value: object) -> str | None:
    return None if value is None else str(value).strip().upper()


def identity_events(today: pa.Table, previous: pa.Table | None, day: date) -> pa.Table:
    """Identity indicators: change since the last known identity, or inconsistency within a day.

    Three kinds: ``changed`` (a field differs from the last known value of the same MMSI),
    ``multiple_values_same_day`` (several values of a field seen in one day) and
    ``imo_shared_by_several_mmsi``. Comparison ignores case and surrounding spaces. A change
    may be a typing error, a data-entry difference or a legitimate renaming.

    Args:
        today: Output of ``identity_day``.
        previous: Identity state up to the previous day, or None for the first day.
        day: Archive day.

    Returns:
        One row per event, with IDENTITY_SCHEMA.
    """
    known = {r["mmsi"]: r for r in previous.to_pylist()} if previous is not None else {}
    counts = {
        "name": "n_names",
        "callsign": "n_callsigns",
        "imo": "n_imos",
        "ship_type": "n_ship_types",
    }
    events: list[dict] = []

    def add(mmsi, kind, field, old, new, details):
        old_s = None if old is None else str(old)
        new_s = None if new is None else str(new)
        events.append(
            {
                "event_id": _event_id(kind, mmsi, field, old_s, new_s, day.isoformat()),
                "mmsi": mmsi,
                "event_type": kind,
                "field": field,
                "old_value": old_s,
                "new_value": new_s,
                "observed_day": day,
                "details": details,
            }
        )

    imo_owners: dict[int, list[int]] = {}
    for row in today.to_pylist():
        mmsi = row["mmsi"]
        for field, count_col in counts.items():
            if (row[count_col] or 0) > 1:
                add(mmsi, "multiple_values_same_day", field, None, row[f"last_{field}"],
                    f"{row[count_col]} distinct values")  # fmt: skip
            before, after = known.get(mmsi, {}).get(field), row[f"last_{field}"]
            if before is not None and after is not None and _norm(before) != _norm(after):
                add(mmsi, "changed", field, before, after, None)
        if row["last_imo"] is not None:
            imo_owners.setdefault(row["last_imo"], []).append(mmsi)
    for imo, owners in imo_owners.items():
        if len(owners) > 1:
            for mmsi in owners:
                add(mmsi, "imo_shared_by_several_mmsi", "imo", None, imo,
                    f"MMSI {sorted(owners)}")  # fmt: skip

    provenance = {
        "detector": "identity",
        "detector_version": DETECTOR_VERSION,
        "parameters": json.dumps({"compare": "case-insensitive, trimmed"}),
        "source": SOURCE,
    }
    rows = [{**e, **provenance} for e in sorted(events, key=lambda e: e["event_id"])]
    return pa.Table.from_pylist(rows, schema=IDENTITY_SCHEMA)


def next_identity_state(previous: pa.Table | None, today: pa.Table, day: date) -> pa.Table:
    """Last known identity of every vessel after ``day`` (today's values win over older ones)."""
    state = {r["mmsi"]: dict(r) for r in previous.to_pylist()} if previous is not None else {}
    for row in today.to_pylist():
        current = state.setdefault(row["mmsi"], {"mmsi": row["mmsi"]})
        for field in IDENTITY_FIELDS:
            if row[f"last_{field}"] is not None:
                current[field] = row[f"last_{field}"]
        current["last_seen_day"] = day
    rows = [
        {
            "mmsi": m,
            **{f: state[m].get(f) for f in IDENTITY_FIELDS},
            "last_seen_day": state[m].get("last_seen_day"),
        }
        for m in sorted(state)
    ]
    return pa.Table.from_pylist(rows, schema=IDENTITY_STATE_SCHEMA)
