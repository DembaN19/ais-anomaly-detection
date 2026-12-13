"""Vessel-hour features: the unit seen by the models.

One row per (MMSI, hour) aggregates the Gold observations of that hour, and the weather joined
to them. A row only uses messages of its own hour, each of which only used its past (Gold): a
score computed for an hour is available at the end of that hour, never earlier. The AIS and
weather blocks are kept apart so that the models can be compared with and without weather on
the same rows (cahier §8). The position and the ship profile are context columns, not model
inputs: a place or a flag must not become an anomaly by itself.
"""

from __future__ import annotations

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

FEATURE_SET_VERSION = "1"
_UTC = pa.timestamp("us", tz="UTC")

AIS_FEATURES = [
    "n_obs", "sog_mean", "sog_std", "sog_max", "calc_speed_max", "speed_inconsistency_abs_mean",
    "distance_m_sum", "dt_prev_max_s", "n_gaps", "n_jumps", "course_change_rate_mean",
    "course_change_max_deg", "heading_cog_diff_mean", "rot_abs_mean", "quality_flag_rate",
]  # fmt: skip
WEATHER_FEATURES = [
    "wind_speed_mean", "wind_gusts_max", "pressure_mean", "wave_height_mean",
    "swell_height_mean", "current_velocity_mean",
]  # fmt: skip
CONTEXT_COLUMNS = ["latitude_mean", "longitude_mean", "ship_type", "length", "weather_missing_rate"]

VESSEL_HOUR_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("hour_ts", _UTC),
        *((name, pa.float64()) for name in AIS_FEATURES),
        *((name, pa.float64()) for name in WEATHER_FEATURES),
        ("latitude_mean", pa.float64()),
        ("longitude_mean", pa.float64()),
        ("ship_type", pa.string()),
        ("length", pa.float64()),
        ("weather_missing_rate", pa.float64()),
        ("feature_set_version", pa.string()),
    ]
)

GOLD_COLUMNS = [
    "mmsi", "ts_utc", "latitude", "longitude", "sog", "cog", "heading", "rot", "ship_type",
    "length", "quality_flags", "dt_prev_s", "distance_prev_m", "calculated_speed_kn",
    "speed_inconsistency_kn", "course_change_deg", "course_change_rate_deg_s", "is_ais_gap",
    "is_position_jump",
]  # fmt: skip
WEATHER_COLUMNS = [
    "mmsi", "ts_utc", "wind_speed_10m_ms", "wind_gusts_10m_ms", "pressure_msl_hpa",
    "wave_height_m", "swell_wave_height_m", "current_velocity_kmh", "era5_missing",
    "marine_missing",
]  # fmt: skip


def _hour(ts: pa.ChunkedArray) -> pa.Array:
    """Start of the hour of each timestamp (UTC)."""
    return pc.floor_temporal(pc.cast(ts, _UTC), unit="hour")


def _as_float(values: pa.ChunkedArray | pa.Array) -> pa.Array:
    return pc.cast(values, pa.float64())


def _ais_block(gold: pa.Table) -> pa.Table:
    """AIS aggregates per (mmsi, hour)."""
    turn = pc.abs(pc.subtract(_as_float(gold["heading"]), gold["cog"]))
    heading_cog = pc.min_element_wise(turn, pc.subtract(360.0, turn))
    table = pa.table(
        {
            "mmsi": gold["mmsi"],
            "hour_ts": _hour(gold["ts_utc"]),
            "sog": gold["sog"],
            "calc": gold["calculated_speed_kn"],
            "incons": pc.abs(gold["speed_inconsistency_kn"]),
            "dist": gold["distance_prev_m"],
            "dt": gold["dt_prev_s"],
            "gap": pc.cast(gold["is_ais_gap"], pa.int64()),
            "jump": pc.cast(gold["is_position_jump"], pa.int64()),
            "turn_rate": gold["course_change_rate_deg_s"],
            "turn": gold["course_change_deg"],
            "hc": heading_cog,
            "rot": pc.abs(gold["rot"]),
            "flagged": pc.cast(pc.greater(gold["quality_flags"], 0), pa.int64()),
            "lat": gold["latitude"],
            "lon": gold["longitude"],
            "ship_type": gold["ship_type"],
            "length": gold["length"],
        }
    )
    agg = table.group_by(["mmsi", "hour_ts"], use_threads=False).aggregate(
        [
            ("sog", "count", pc.CountOptions(mode="all")), ("sog", "mean"), ("sog", "stddev"),
            ("sog", "max"), ("calc", "max"), ("incons", "mean"), ("dist", "sum"), ("dt", "max"),
            ("gap", "sum"), ("jump", "sum"), ("turn_rate", "mean"), ("turn", "max"),
            ("hc", "mean"), ("rot", "mean"), ("flagged", "mean"), ("lat", "mean"),
            ("lon", "mean"), ("ship_type", "last"), ("length", "max"),
        ]
    )  # fmt: skip
    names = {
        "sog_count": "n_obs", "sog_mean": "sog_mean", "sog_stddev": "sog_std",
        "sog_max": "sog_max", "calc_max": "calc_speed_max",
        "incons_mean": "speed_inconsistency_abs_mean", "dist_sum": "distance_m_sum",
        "dt_max": "dt_prev_max_s", "gap_sum": "n_gaps", "jump_sum": "n_jumps",
        "turn_rate_mean": "course_change_rate_mean", "turn_max": "course_change_max_deg",
        "hc_mean": "heading_cog_diff_mean", "rot_mean": "rot_abs_mean",
        "flagged_mean": "quality_flag_rate", "lat_mean": "latitude_mean",
        "lon_mean": "longitude_mean", "ship_type_last": "ship_type", "length_max": "length",
    }  # fmt: skip
    return agg.rename_columns([names.get(name, name) for name in agg.column_names])


def _weather_block(weather: pa.Table) -> pa.Table:
    """Weather aggregates per (mmsi, hour), and the share of rows lacking a source."""
    missing = pc.or_(weather["era5_missing"], weather["marine_missing"])
    table = pa.table(
        {
            "mmsi": weather["mmsi"],
            "hour_ts": _hour(weather["ts_utc"]),
            "wind": weather["wind_speed_10m_ms"],
            "gust": weather["wind_gusts_10m_ms"],
            "pressure": weather["pressure_msl_hpa"],
            "wave": weather["wave_height_m"],
            "swell": weather["swell_wave_height_m"],
            "current": weather["current_velocity_kmh"],
            "missing": pc.cast(missing, pa.float64()),
        }
    )
    agg = table.group_by(["mmsi", "hour_ts"], use_threads=False).aggregate(
        [("wind", "mean"), ("gust", "max"), ("pressure", "mean"), ("wave", "mean"),
         ("swell", "mean"), ("current", "mean"), ("missing", "mean")]
    )  # fmt: skip
    names = {
        "wind_mean": "wind_speed_mean", "gust_max": "wind_gusts_max",
        "pressure_mean": "pressure_mean", "wave_mean": "wave_height_mean",
        "swell_mean": "swell_height_mean", "current_mean": "current_velocity_mean",
        "missing_mean": "weather_missing_rate",
    }  # fmt: skip
    return agg.rename_columns([names.get(name, name) for name in agg.column_names])


def vessel_hours(gold: pa.Table, weather: pa.Table | None) -> pa.Table:
    """Vessel-hour feature rows of one day.

    Args:
        gold: Gold observations of the day (at least GOLD_COLUMNS).
        weather: Weather joined to the same observations (WEATHER_COLUMNS), or None when the
            weather layer is disabled (weather features are then null).

    Returns:
        One row per (mmsi, hour) with VESSEL_HOUR_SCHEMA, sorted by mmsi then hour.
    """
    if gold.num_rows == 0:
        return VESSEL_HOUR_SCHEMA.empty_table()
    table = _ais_block(gold.select(GOLD_COLUMNS))
    if weather is not None and weather.num_rows:
        table = table.join(
            _weather_block(weather.select(WEATHER_COLUMNS)),
            ["mmsi", "hour_ts"],
            join_type="left outer",
        )
    table = table.append_column(
        "feature_set_version", pa.repeat(FEATURE_SET_VERSION, table.num_rows)
    )
    columns = []
    for field in VESSEL_HOUR_SCHEMA:
        if field.name in table.column_names:
            columns.append(pc.cast(table[field.name], field.type))
        elif field.name == "weather_missing_rate":
            columns.append(pa.repeat(pa.scalar(1.0), table.num_rows))
        else:
            columns.append(pa.nulls(table.num_rows, field.type))
    result = pa.Table.from_arrays(columns, schema=VESSEL_HOUR_SCHEMA)
    return result.sort_by([("mmsi", "ascending"), ("hour_ts", "ascending")])


def to_matrix(table: pa.Table, names: list[str]) -> np.ndarray:
    """Float matrix of the named columns (null -> NaN)."""
    if table.num_rows == 0:
        return np.zeros((0, len(names)))
    # Filled column by column: no list of columns and no stacked copy beside the matrix.
    matrix = np.empty((table.num_rows, len(names)), dtype=np.float64)
    for k, name in enumerate(names):
        matrix[:, k] = pc.fill_null(pc.cast(table[name], pa.float64()), np.nan).to_numpy()
    return matrix
