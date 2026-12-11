"""Gold ML layer: observation-level features and per-vessel daily aggregates.

Features use only the past of each vessel: the previous message of the same MMSI, taken from
the day itself or, for the first message of the day, from the last message of the previous
day (``carry``). Nothing from a later message enters a row, so a prediction at time t never
consumes information unavailable at t. The Gold columns are statistical/behavioural signals,
not judgements: a gap, a jump or a speed inconsistency is not proof of anything.
"""

from __future__ import annotations

import math
from collections.abc import Iterator

import pyarrow as pa
import pyarrow.compute as pc

FEATURE_VERSION = "2"
EARTH_RADIUS_M = 6_371_008.8
MS_TO_KNOTS = 1.943844

BASE_COLUMNS = [
    "ts_utc", "mmsi", "latitude", "longitude", "sog", "cog", "heading", "rot", "nav_status",
    "ship_type", "length", "width", "draught", "quality_flags",
]  # fmt: skip
SELECTION_COLUMNS = [*BASE_COLUMNS, "mobile_type", "is_quarantined"]

FEATURE_SCHEMA = pa.schema(
    [
        *(field for field in (
            ("ts_utc", pa.timestamp("us", tz="UTC")), ("mmsi", pa.int64()),
            ("latitude", pa.float64()), ("longitude", pa.float64()), ("sog", pa.float64()),
            ("cog", pa.float64()), ("heading", pa.int32()), ("rot", pa.float64()),
            ("nav_status", pa.string()), ("ship_type", pa.string()), ("length", pa.float64()),
            ("width", pa.float64()), ("draught", pa.float64()), ("quality_flags", pa.int32()),
            ("prev_ts_utc", pa.timestamp("us", tz="UTC")), ("prev_latitude", pa.float64()),
            ("prev_longitude", pa.float64()),
            ("dt_prev_s", pa.float64()), ("ais_gap_duration_s", pa.float64()),
            ("distance_prev_m", pa.float64()), ("calculated_speed_kn", pa.float64()),
            ("speed_inconsistency_kn", pa.float64()), ("course_change_deg", pa.float64()),
            ("course_change_rate_deg_s", pa.float64()), ("is_ais_gap", pa.bool_()),
            ("is_position_jump", pa.bool_()), ("has_previous", pa.bool_()),
            ("feature_version", pa.string()),
        )),
    ]
)  # fmt: skip

VESSEL_DAY_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("n_obs", pa.int64()),
        ("first_ts", pa.timestamp("us", tz="UTC")),
        ("last_ts", pa.timestamp("us", tz="UTC")),
        ("n_gaps", pa.int64()),
        ("max_gap_s", pa.float64()),
        ("n_jumps", pa.int64()),
        ("max_calculated_speed_kn", pa.float64()),
        ("mean_sog_kn", pa.float64()),
        ("max_course_change_deg", pa.float64()),
        ("max_quality_flags", pa.int32()),
        ("feature_version", pa.string()),
    ]
)


def select_vessel_rows(silver: pa.Table, mobile_types: tuple[str, ...]) -> pa.Table:
    """Keep the usable vessel rows: not quarantined, of a configured mobile type.

    Args:
        silver: A Silver table containing at least SELECTION_COLUMNS.
        mobile_types: Accepted "Type of mobile" values.

    Returns:
        The rows, restricted to BASE_COLUMNS.
    """
    wanted = pc.is_in(silver["mobile_type"], value_set=pa.array(list(mobile_types), pa.string()))
    keep = pc.and_(pc.fill_null(wanted, False), pc.invert(silver["is_quarantined"]))
    return silver.filter(keep).select(BASE_COLUMNS)


def last_per_vessel(rows: pa.Table) -> pa.Table:
    """Last message of each MMSI (the hand-over to the next day).

    Args:
        rows: Vessel rows of one day.

    Returns:
        One row per MMSI, the latest by ``ts_utc``.
    """
    ordered = rows.sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
    n = ordered.num_rows
    if n == 0:
        return ordered
    mmsi = ordered["mmsi"].combine_chunks()
    is_last = pa.concat_arrays(
        [pc.not_equal(mmsi.slice(1), mmsi.slice(0, n - 1)), pa.array([True])]
    )
    return ordered.filter(is_last)


def haversine_m(lat1: pa.Array, lon1: pa.Array, lat2: pa.Array, lon2: pa.Array) -> pa.Array:
    """Great-circle distance in metres between two sets of positions (degrees).

    Args:
        lat1: Latitudes of the first positions.
        lon1: Longitudes of the first positions.
        lat2: Latitudes of the second positions.
        lon2: Longitudes of the second positions.

    Returns:
        Float array of distances; null where an input is null.
    """
    rad = math.pi / 180.0
    dlat = pc.multiply(pc.subtract(lat1, lat2), rad / 2)
    dlon = pc.multiply(pc.subtract(lon1, lon2), rad / 2)
    a = pc.add(
        pc.power(pc.sin(dlat), 2),
        pc.multiply(
            pc.multiply(pc.cos(pc.multiply(lat1, rad)), pc.cos(pc.multiply(lat2, rad))),
            pc.power(pc.sin(dlon), 2),
        ),
    )
    a = pc.min_element_wise(pc.max_element_wise(a, 0.0), 1.0)
    return pc.multiply(pc.asin(pc.sqrt(a)), 2 * EARTH_RADIUS_M)


def _previous(values: pa.Array) -> pa.Array:
    """The value of the row before (null for the first row)."""
    return pa.concat_arrays([pa.nulls(1, values.type), values.slice(0, len(values) - 1)])


def mmsi_ranges(mmsi: pa.ChunkedArray, max_rows: int) -> list[tuple[int, int]]:
    """Cut the MMSIs of a day into contiguous ranges of about ``max_rows`` rows each.

    Args:
        mmsi: MMSI of every row (no null).
        max_rows: Rows from which a range is closed; one vessel is never split.

    Returns:
        Ascending (first, last) MMSI pairs, both inclusive.
    """
    counts = pc.value_counts(mmsi)
    order = pc.sort_indices(counts.field("values"))
    values = counts.field("values").take(order).to_pylist()
    sizes = counts.field("counts").take(order).to_pylist()
    ranges: list[tuple[int, int]] = []
    start, total = None, 0
    for value, size in zip(values, sizes, strict=True):
        start = value if start is None else start
        total += size
        if total >= max_rows:
            ranges.append((start, value))
            start, total = None, 0
    if start is not None:
        ranges.append((start, values[-1]))
    return ranges


def rows_in_mmsi_range(table: pa.Table, first: int, last: int) -> pa.Table:
    """Rows of ``table`` whose MMSI lies in [first, last]."""
    mmsi = table["mmsi"]
    return table.filter(pc.and_(pc.greater_equal(mmsi, first), pc.less_equal(mmsi, last)))


def compute_features(
    rows: pa.Table,
    carry: pa.Table | None,
    gap_threshold_s: int,
    jump_speed_knots: float,
    max_rows: int = 1_000_000,
) -> pa.Table:
    """Compute the observation-level features of a day.

    A feature only looks at the previous message of the same vessel, so the day is computed
    by contiguous MMSI ranges and the pieces put back in order: on a whole day at once the
    intermediate arrays took 6.5 GB (7.8 M rows on 2025-01-01), past the Airflow worker.

    Args:
        rows: Vessel rows of the day (see ``select_vessel_rows``).
        carry: Last message per vessel of the previous day, or None for the first day.
        gap_threshold_s: Silence from which a message is flagged ``is_ais_gap``.
        jump_speed_knots: Calculated speed from which a message is flagged ``is_position_jump``.
        max_rows: Rows computed together, at most (one vessel is never split).

    Returns:
        A table with FEATURE_SCHEMA, sorted by (mmsi, ts_utc), carry rows excluded.
    """
    parts = list(feature_slices(rows, carry, gap_threshold_s, jump_speed_knots, max_rows))
    return parts[0] if len(parts) == 1 else pa.concat_tables(parts)


def feature_slices(
    rows: pa.Table,
    carry: pa.Table | None,
    gap_threshold_s: int,
    jump_speed_knots: float,
    max_rows: int = 1_000_000,
) -> Iterator[pa.Table]:
    """Yield the features of a day one contiguous MMSI range at a time, in (mmsi, ts_utc) order.

    Put end to end, the slices are ``compute_features``. A caller that writes each slice as it
    comes never holds the whole day of features: past 9.8 M rows (2025-01-16) the whole table
    next to the rows took the Airflow worker beyond its memory.

    Args:
        rows: Vessel rows of the day (see ``select_vessel_rows``).
        carry: Last message per vessel of the previous day, or None for the first day.
        gap_threshold_s: Silence from which a message is flagged ``is_ais_gap``.
        jump_speed_knots: Calculated speed from which a message is flagged ``is_position_jump``.
        max_rows: Rows computed together, at most (one vessel is never split).

    Yields:
        Tables with FEATURE_SCHEMA, carry rows excluded; a single (maybe empty) one for a
        day of at most ``max_rows`` rows.
    """
    if rows.num_rows <= max_rows:
        yield _features_of(rows, carry, gap_threshold_s, jump_speed_knots)
        return
    for first, last in mmsi_ranges(rows["mmsi"], max_rows):
        yield _features_of(
            rows_in_mmsi_range(rows, first, last),
            None if carry is None else rows_in_mmsi_range(carry, first, last),
            gap_threshold_s,
            jump_speed_knots,
        )


def _features_of(
    rows: pa.Table,
    carry: pa.Table | None,
    gap_threshold_s: int,
    jump_speed_knots: float,
) -> pa.Table:
    """Features of a set of whole vessels, in one pass (see ``compute_features``).

    Args:
        rows: Vessel rows, every message of each vessel present.
        carry: Last message per vessel of the previous day, or None.
        gap_threshold_s: Silence from which a message is flagged ``is_ais_gap``.
        jump_speed_knots: Calculated speed from which a message is flagged ``is_position_jump``.

    Returns:
        A table with FEATURE_SCHEMA, sorted by (mmsi, ts_utc), carry rows excluded.
    """
    day = rows.append_column("is_carry", pa.repeat(False, rows.num_rows))
    parts = [day]
    if carry is not None and carry.num_rows:
        parts.insert(0, carry.append_column("is_carry", pa.repeat(True, carry.num_rows)))
    combined = pa.concat_tables(parts).sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
    if combined.num_rows == 0:
        return FEATURE_SCHEMA.empty_table()

    col = {name: combined[name].combine_chunks() for name in combined.column_names}
    mmsi, ts, lat, lon = col["mmsi"], col["ts_utc"], col["latitude"], col["longitude"]
    same = pc.fill_null(pc.equal(mmsi, _previous(mmsi)), False)
    null_f = pa.scalar(None, pa.float64())

    elapsed = pc.cast(pc.subtract(ts, _previous(ts)), pa.int64())
    dt = pc.if_else(same, pc.divide(pc.cast(elapsed, pa.float64()), 1e6), null_f)

    prev_lat, prev_lon = _previous(lat), _previous(lon)
    distance = pc.if_else(same, haversine_m(lat, lon, prev_lat, prev_lon), null_f)

    usable_dt = pc.fill_null(pc.greater_equal(dt, 1.0), False)
    speed = pc.if_else(usable_dt, pc.multiply(pc.divide(distance, dt), MS_TO_KNOTS), null_f)
    inconsistency = pc.subtract(col["sog"], speed)

    turn = pc.abs(pc.subtract(col["cog"], _previous(col["cog"])))
    turn = pc.if_else(same, pc.min_element_wise(turn, pc.subtract(360.0, turn)), null_f)
    turn_rate = pc.if_else(usable_dt, pc.divide(turn, dt), null_f)

    is_gap = pc.fill_null(pc.greater_equal(dt, float(gap_threshold_s)), False)
    is_jump = pc.fill_null(pc.greater(speed, jump_speed_knots), False)
    features = {
        **{name: col[name] for name in BASE_COLUMNS},
        "prev_ts_utc": pc.if_else(same, _previous(ts), pa.scalar(None, ts.type)),
        "prev_latitude": pc.if_else(same, prev_lat, null_f),
        "prev_longitude": pc.if_else(same, prev_lon, null_f),
        "dt_prev_s": dt,
        "ais_gap_duration_s": pc.if_else(is_gap, dt, null_f),
        "distance_prev_m": distance,
        "calculated_speed_kn": speed,
        "speed_inconsistency_kn": inconsistency,
        "course_change_deg": turn,
        "course_change_rate_deg_s": turn_rate,
        "is_ais_gap": is_gap,
        "is_position_jump": is_jump,
        "has_previous": same,
        "feature_version": pa.repeat(FEATURE_VERSION, len(mmsi)),
    }
    table = pa.Table.from_arrays(
        [pc.cast(features[f.name], f.type) for f in FEATURE_SCHEMA], schema=FEATURE_SCHEMA
    )
    return table.filter(pc.invert(col["is_carry"]))


def vessel_day(features: pa.Table) -> pa.Table:
    """Aggregate the observation-level features per vessel for the day.

    Args:
        features: Output of ``compute_features``.

    Returns:
        One row per MMSI with VESSEL_DAY_SCHEMA.
    """
    if features.num_rows == 0:
        return VESSEL_DAY_SCHEMA.empty_table()
    table = features.append_column("gap_i", pc.cast(features["is_ais_gap"], pa.int64()))
    table = table.append_column("jump_i", pc.cast(features["is_position_jump"], pa.int64()))
    agg = table.group_by("mmsi").aggregate(
        [
            ("ts_utc", "min"),
            ("ts_utc", "max"),
            ("ts_utc", "count"),
            ("gap_i", "sum"),
            ("dt_prev_s", "max"),
            ("jump_i", "sum"),
            ("calculated_speed_kn", "max"),
            ("sog", "mean"),
            ("course_change_deg", "max"),
            ("quality_flags", "max"),
        ]
    )
    out = {
        "mmsi": agg["mmsi"],
        "n_obs": agg["ts_utc_count"],
        "first_ts": agg["ts_utc_min"],
        "last_ts": agg["ts_utc_max"],
        "n_gaps": agg["gap_i_sum"],
        "max_gap_s": agg["dt_prev_s_max"],
        "n_jumps": agg["jump_i_sum"],
        "max_calculated_speed_kn": agg["calculated_speed_kn_max"],
        "mean_sog_kn": agg["sog_mean"],
        "max_course_change_deg": agg["course_change_deg_max"],
        "max_quality_flags": agg["quality_flags_max"],
        "feature_version": pa.repeat(FEATURE_VERSION, agg.num_rows),
    }
    arrays = [pc.cast(out[f.name], f.type) for f in VESSEL_DAY_SCHEMA]
    return pa.Table.from_arrays(arrays, schema=VESSEL_DAY_SCHEMA).sort_by("mmsi")
