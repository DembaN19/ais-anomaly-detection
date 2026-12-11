"""Weather and sea state joined to the Gold ML observations, without leaking the future.

Source: Open-Meteo (ERA5 reanalysis and Marine), retained at step 1 (``docs/cdc-v2/01-sources.md``),
free for non-commercial use. The values are fetched per grid cell (``grid_deg``, ERA5 native
0.25 degree by default) and cached per source and month in the object store, so a cell is asked
once per month and not once per day (the free quota counts every location of a request).

Join rule, for an observation at time t in cell c: the hourly value of c valid at
``floor(t, hour)``, which is never later than t. Each row keeps the validity time, the lag, the
distance to the grid point, the method and a ``<source>_missing`` flag. ERA5 is published with a
delay of about five days: hours not yet published are not cached, the day is marked ``partial``
and the daily run fetches them again later (re-enrichment).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma.gold import haversine_m, mmsi_ranges, rows_in_mmsi_range

WEATHER_VERSION = "1"
METHOD = "nearest_grid_cell_previous_hour"
BATCH_LOCATIONS = 50
_UTC = pa.timestamp("us", tz="UTC")
logger = logging.getLogger(__name__)


class WeatherSourceError(RuntimeError):
    """The weather service refused or failed a request (quota, outage)."""


class WeatherQuotaError(WeatherSourceError):
    """The daily or hourly request quota is spent: nothing more until it is reset."""


_QUOTA_REASONS = ("Daily API request limit exceeded", "Hourly API request limit exceeded")


@dataclass(frozen=True)
class WeatherSource:
    """One Open-Meteo endpoint and the variables taken from it.

    Attributes:
        name: Short name, used as column prefix and in the cache path.
        url: Endpoint.
        variables: Open-Meteo variable name -> output column name (unit in the name).
        params: Extra query parameters (model, units).
        provenance: Human-readable origin stored with the values.
    """

    name: str
    url: str
    variables: dict[str, str]
    params: dict[str, str]
    provenance: str


ERA5 = WeatherSource(
    name="era5",
    url="https://archive-api.open-meteo.com/v1/archive",
    variables={
        "wind_speed_10m": "wind_speed_10m_ms",
        "wind_direction_10m": "wind_direction_10m_deg",
        "wind_gusts_10m": "wind_gusts_10m_ms",
        "pressure_msl": "pressure_msl_hpa",
        "temperature_2m": "temperature_2m_c",
    },
    params={"models": "era5", "wind_speed_unit": "ms"},
    provenance="Open-Meteo historical API, ECMWF ERA5 0.25 deg hourly",
)
MARINE = WeatherSource(
    name="marine",
    url="https://marine-api.open-meteo.com/v1/marine",
    variables={
        "wave_height": "wave_height_m",
        "wave_direction": "wave_direction_deg",
        "wave_period": "wave_period_s",
        "swell_wave_height": "swell_wave_height_m",
        "ocean_current_velocity": "current_velocity_kmh",
        "ocean_current_direction": "current_direction_deg",
    },
    params={},
    provenance="Open-Meteo marine API (best-match wave and current models), hourly",
)
SOURCES = {source.name: source for source in (ERA5, MARINE)}


def served_by(source: WeatherSource, api_url: str | None) -> WeatherSource:
    """The source asked to another Open-Meteo server, such as a self-hosted one.

    The path (``/v1/archive``, ``/v1/marine``) and the parameters stay: a server synchronised
    from the Open-Meteo open-data bucket answers the same values as the public API.

    Args:
        source: Public source.
        api_url: Base URL of the server (``http://open-meteo:8080``); empty keeps the public API.

    Returns:
        The source with its URL on that server.
    """
    if not api_url:
        return source
    return replace(source, url=api_url.rstrip("/") + urlsplit(source.url).path)


def cache_schema(source: WeatherSource) -> pa.Schema:
    """Schema of the cached hourly values of a source (one row per cell and hour)."""
    return pa.schema(
        [
            ("cell_i", pa.int32()),
            ("cell_j", pa.int32()),
            ("hour", pa.int64()),
            ("grid_latitude", pa.float64()),
            ("grid_longitude", pa.float64()),
            *((column, pa.float64()) for column in source.variables.values()),
            ("fetched_at", _UTC),
        ]
    )


def observation_keys(features: pa.Table, grid_deg: float) -> pa.Table:
    """Grid cell and validity hour of every Gold observation.

    Args:
        features: Gold rows with ``mmsi``, ``ts_utc``, ``latitude``, ``longitude``.
        grid_deg: Grid step in degrees.

    Returns:
        The four columns plus ``cell_i``, ``cell_j`` (cell indices) and ``hour`` (whole hours
        since the epoch, floor of ``ts_utc``).
    """
    base = features.select(["mmsi", "ts_utc", "latitude", "longitude"])
    seconds = pc.divide(pc.cast(pc.cast(base["ts_utc"], _UTC), pa.int64()), 1_000_000)
    hour = pc.divide(seconds, 3600)  # integer division: floor for positive times
    cell_i = pc.cast(pc.round(pc.divide(base["latitude"], grid_deg)), pa.int32())
    cell_j = pc.cast(pc.round(pc.divide(base["longitude"], grid_deg)), pa.int32())
    return (
        base.append_column("cell_i", cell_i)
        .append_column("cell_j", cell_j)
        .append_column("hour", pc.cast(hour, pa.int64()))
    )


def in_bbox(table: pa.Table, bbox: tuple[float, float, float, float]) -> pa.Array:
    """Mask of the rows whose ``latitude`` / ``longitude`` fall in ``bbox``.

    Args:
        table: Rows with ``latitude`` and ``longitude``.
        bbox: (lon_min, lat_min, lon_max, lat_max).

    Returns:
        A boolean array (null positions are outside).
    """
    lon_min, lat_min, lon_max, lat_max = bbox
    lat, lon = table["latitude"], table["longitude"]
    inside = pc.and_(
        pc.and_(pc.greater_equal(lat, lat_min), pc.less_equal(lat, lat_max)),
        pc.and_(pc.greater_equal(lon, lon_min), pc.less_equal(lon, lon_max)),
    )
    return pc.fill_null(inside, False)


def cells_of(keys: pa.Table) -> list[tuple[int, int]]:
    """Distinct (cell_i, cell_j) of the observation keys, sorted."""
    distinct = keys.group_by(["cell_i", "cell_j"]).aggregate([])
    return sorted(zip(distinct["cell_i"].to_pylist(), distinct["cell_j"].to_pylist(), strict=True))


def _hour_of(day: date) -> int:
    """Whole hours since the epoch at 00:00 UTC of ``day``."""
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()) // 3600


def month_bounds(day: date) -> tuple[date, date]:
    """First and last day of the month of ``day``."""
    first = day.replace(day=1)
    following = (first + timedelta(days=32)).replace(day=1)
    return first, following - timedelta(days=1)


def _get_with_retry(client: httpx.Client, url: str, params: dict[str, Any]) -> Any:
    """GET a JSON document, retrying rate limits and server errors a few times.

    Raises:
        WeatherQuotaError: At once when the daily or hourly quota is spent (waiting seconds
            would not help, and every retry is counted).
        WeatherSourceError: After the last attempt, or at once on another client error.
    """
    delay = 5.0
    for attempt in range(4):
        response = client.get(url, params=params)
        if response.status_code == 200:
            return response.json()
        if response.status_code == 429 and any(r in response.text for r in _QUOTA_REASONS):
            raise WeatherQuotaError(f"{url}: HTTP 429 {response.text[:200]}")
        if response.status_code != 429 and response.status_code < 500:
            raise WeatherSourceError(f"{url}: HTTP {response.status_code} {response.text[:200]}")
        if attempt < 3:
            logger.warning("weather %s: HTTP %s, retry in %.0fs", url, response.status_code, delay)
            time.sleep(delay)
            delay *= 4
    raise WeatherSourceError(f"{url}: HTTP {response.status_code} {response.text[:200]}")


def _parse_location(
    source: WeatherSource, cell: tuple[int, int], payload: dict[str, Any]
) -> dict[str, list]:
    """Columns of one location of an Open-Meteo answer (one row per hour)."""
    hourly = payload["hourly"]
    n = len(hourly["time"])
    columns: dict[str, list] = {
        "cell_i": [cell[0]] * n,
        "cell_j": [cell[1]] * n,
        "hour": [int(t) // 3600 for t in hourly["time"]],
        "grid_latitude": [payload["latitude"]] * n,
        "grid_longitude": [payload["longitude"]] * n,
    }
    for variable, column in source.variables.items():
        columns[column] = hourly.get(variable, [None] * n)
    return columns


def fetch_cells(
    client: httpx.Client,
    source: WeatherSource,
    cells: list[tuple[int, int]],
    start: date,
    end: date,
    grid_deg: float,
) -> pa.Table:
    """Hourly values of a source for grid cells over [start, end], several cells per request.

    Args:
        client: HTTP client.
        source: Endpoint and variables.
        cells: Cell indices; the point asked is the cell centre.
        start: First day (inclusive).
        end: Last day (inclusive).
        grid_deg: Grid step in degrees.

    Returns:
        A table with ``cache_schema(source)`` (``fetched_at`` = now).
    """
    schema = cache_schema(source)
    fetched_at = datetime.now(UTC)
    parts = []
    for offset in range(0, len(cells), BATCH_LOCATIONS):
        batch = cells[offset : offset + BATCH_LOCATIONS]
        params = {
            "latitude": ",".join(f"{i * grid_deg:.4f}" for i, _ in batch),
            "longitude": ",".join(f"{j * grid_deg:.4f}" for _, j in batch),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "hourly": ",".join(source.variables),
            "timezone": "GMT",
            "timeformat": "unixtime",
            **source.params,
        }
        payload = _get_with_retry(client, source.url, params)
        locations = payload if isinstance(payload, list) else [payload]
        for cell, location in zip(batch, locations, strict=True):
            columns = _parse_location(source, cell, location)
            columns["fetched_at"] = [fetched_at] * len(columns["hour"])
            parts.append(pa.table(columns, schema=schema))
    return pa.concat_tables(parts) if parts else schema.empty_table()


def drop_unpublished(table: pa.Table, source: WeatherSource, lag_days: int) -> pa.Table:
    """Remove the hours not yet published: every variable null and recent at fetch time.

    Open-Meteo answers with nulls for the hours ERA5 has not covered yet; caching them would
    freeze the gap. Old all-null rows (land points of the Marine model) are real and kept.

    Args:
        table: Freshly fetched rows.
        source: Their source.
        lag_days: How far back from the fetch time a null row may still be filled later.

    Returns:
        The rows that may be cached.
    """
    if table.num_rows == 0:
        return table
    all_null = None
    for column in source.variables.values():
        is_null = pc.is_null(table[column])
        all_null = is_null if all_null is None else pc.and_(all_null, is_null)
    fetched_hour = pc.divide(pc.cast(table["fetched_at"], pa.int64()), 3_600_000_000)
    recent = pc.greater_equal(table["hour"], pc.subtract(fetched_hour, lag_days * 24))
    return table.filter(pc.invert(pc.and_(all_null, recent)))


def _cell_code(cell_i: pa.Array, cell_j: pa.Array) -> pa.Array:
    """One int64 per cell, for set membership tests."""
    return pc.add(pc.multiply(pc.cast(cell_i, pa.int64()), 100_000), pc.cast(cell_j, pa.int64()))


def stale_cells(
    cache: pa.Table, cells: Iterable[tuple[int, int]], day: date
) -> dict[tuple[int, int], int | None]:
    """Cells whose cached hours do not reach the end of ``day``.

    Args:
        cache: Cached rows of the month.
        cells: Cells needed by the day.
        day: Day to cover.

    Returns:
        For each stale cell, its last cached hour (None when the cell is not cached at all).
    """
    last_needed = _hour_of(day) + 23
    latest: dict[tuple[int, int], int] = {}
    if cache.num_rows:
        agg = cache.group_by(["cell_i", "cell_j"]).aggregate([("hour", "max")])
        for i, j, hour in zip(
            agg["cell_i"].to_pylist(), agg["cell_j"].to_pylist(), agg["hour_max"].to_pylist(),
            strict=True,
        ):  # fmt: skip
            latest[(i, j)] = hour
    return {cell: latest.get(cell) for cell in cells if latest.get(cell, -1) < last_needed}


def merge_cache(cache: pa.Table, fresh: pa.Table) -> pa.Table:
    """Replace the cached (cell, hour) rows present in ``fresh`` and add the new ones."""
    if fresh.num_rows == 0:
        return cache
    if cache.num_rows == 0:
        return fresh
    fresh_codes = pc.add(
        pc.multiply(_cell_code(fresh["cell_i"], fresh["cell_j"]), 10_000_000), fresh["hour"]
    )
    old_codes = pc.add(
        pc.multiply(_cell_code(cache["cell_i"], cache["cell_j"]), 10_000_000), cache["hour"]
    )
    kept = cache.filter(pc.invert(pc.is_in(old_codes, value_set=fresh_codes.combine_chunks())))
    return pa.concat_tables([kept, fresh]).sort_by(
        [("cell_i", "ascending"), ("cell_j", "ascending"), ("hour", "ascending")]
    )


def fetch_window(day: date, last_hour: int | None, today: date) -> tuple[date, date]:
    """Days to ask for a stale cell: the whole month, or from its last cached day.

    Args:
        day: Day that needs the cell.
        last_hour: Last cached hour of the cell, None when it is not cached.
        today: Current date (nothing after it is asked).

    Returns:
        First and last day of the request, within the month of ``day``.
    """
    first, last = month_bounds(day)
    if last_hour is not None:
        cached_day = datetime.fromtimestamp(last_hour * 3600, UTC).date()
        first = max(first, cached_day)
    return first, min(last, today)


def join_weather(
    keys: pa.Table, caches: dict[str, pa.Table], max_rows: int = 1_000_000
) -> pa.Table:
    """Attach to every observation the values valid at the start of its hour.

    The join runs on contiguous MMSI ranges and the pieces are put back in order: each join
    copies the observations, and on a whole day (8 M rows) the Airflow worker ran out of
    memory.

    Args:
        keys: Output of ``observation_keys``.
        caches: Cached rows per source name (covering the hours of the day).
        max_rows: Observations joined together, at most (one vessel is never split).

    Returns:
        One row per observation, sorted by (mmsi, ts_utc): keys, ``weather_valid_ts``,
        ``weather_lag_s``, then per source its distance to the grid point, its variables and
        ``<source>_missing``; and the method and version.
    """
    if keys.num_rows <= max_rows:
        return _join_slice(keys, caches)
    return pa.concat_tables(
        [
            _join_slice(rows_in_mmsi_range(keys, first, last), caches)
            for first, last in mmsi_ranges(keys["mmsi"], max_rows)
        ]
    )


def _join_slice(keys: pa.Table, caches: dict[str, pa.Table]) -> pa.Table:
    """Weather join of a set of observations in one pass (see ``join_weather``).

    Args:
        keys: Output of ``observation_keys``, or a part of it.
        caches: Cached rows per source name.

    Returns:
        The joined rows, sorted by (mmsi, ts_utc).
    """
    table = keys
    for name, cache in caches.items():
        source = SOURCES[name]
        right = cache.select(
            ["cell_i", "cell_j", "hour", "grid_latitude", "grid_longitude",
             *source.variables.values()]
        )  # fmt: skip
        table = table.join(right, ["cell_i", "cell_j", "hour"], join_type="left outer")
        missing = pc.is_null(table["grid_latitude"])
        distance = haversine_m(
            table["latitude"], table["longitude"], table["grid_latitude"], table["grid_longitude"]
        )
        table = table.drop_columns(["grid_latitude", "grid_longitude"])
        table = table.append_column(f"{name}_cell_distance_m", distance)
        table = table.append_column(f"{name}_missing", missing)
    valid_s = pc.multiply(table["hour"], 3600)
    valid_ts = pc.cast(pc.multiply(valid_s, 1_000_000), pa.timestamp("us"))
    lag_s = pc.subtract(
        pc.divide(pc.cast(pc.cast(table["ts_utc"], _UTC), pa.int64()), 1e6),
        pc.cast(valid_s, pa.float64()),
    )
    table = table.append_column("weather_valid_ts", pc.cast(valid_ts, _UTC))
    table = table.append_column("weather_lag_s", lag_s)
    table = table.append_column("weather_method", pa.repeat(METHOD, table.num_rows))
    table = table.append_column("weather_version", pa.repeat(WEATHER_VERSION, table.num_rows))
    table = table.drop_columns(["cell_i", "cell_j", "hour"])
    return table.sort_by([("mmsi", "ascending"), ("ts_utc", "ascending")])
