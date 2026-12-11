from datetime import UTC, date, datetime, timedelta

import httpx
import pyarrow as pa
import pytest
from dma_fakes import DAY_LIMIT, weather_response

from services.dma_pipeline.src.ais_dma import weather

DAY = date(2025, 3, 10)
STEP = 0.25


def _ts(hh: int, mm: int, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=UTC)


def _features(rows: list[tuple[int, datetime, float, float]]) -> pa.Table:
    return pa.table(
        {
            "mmsi": pa.array([r[0] for r in rows], pa.int64()),
            "ts_utc": pa.array([r[1] for r in rows], pa.timestamp("us", tz="UTC")),
            "latitude": [r[2] for r in rows],
            "longitude": [r[3] for r in rows],
        }
    )


def _cache(hours: dict[int, float], cell: tuple[int, int] = (222, 48)) -> pa.Table:
    """ERA5 cache for one cell: hour offset within DAY -> wind speed."""
    base = int(_ts(0, 0).timestamp()) // 3600
    n = len(hours)
    columns = {
        "cell_i": [cell[0]] * n,
        "cell_j": [cell[1]] * n,
        "hour": [base + h for h in hours],
        "grid_latitude": [cell[0] * STEP] * n,
        "grid_longitude": [cell[1] * STEP] * n,
        **{column: [None] * n for column in weather.ERA5.variables.values()},
        "fetched_at": [_ts(0, 0, DAY + timedelta(days=30))] * n,
    }
    columns["wind_speed_10m_ms"] = list(hours.values())
    return pa.table(columns, schema=weather.cache_schema(weather.ERA5))


def test_observation_uses_the_value_of_the_start_of_its_hour_never_a_later_one():
    keys = weather.observation_keys(_features([(1, _ts(10, 59), 55.5, 12.0)]), STEP)
    joined = weather.join_weather(keys, {"era5": _cache({10: 7.0, 11: 99.0})}).to_pylist()[0]
    assert joined["wind_speed_10m_ms"] == 7.0
    assert joined["weather_valid_ts"] == _ts(10, 0) and joined["weather_lag_s"] == 59 * 60
    assert joined["era5_missing"] is False and joined["era5_cell_distance_m"] < 20_000


def test_an_hour_absent_from_the_cache_is_flagged_missing():
    keys = weather.observation_keys(_features([(1, _ts(12, 0), 55.5, 12.0)]), STEP)
    joined = weather.join_weather(keys, {"era5": _cache({10: 7.0})}).to_pylist()[0]
    assert joined["era5_missing"] is True and joined["wind_speed_10m_ms"] is None


def test_join_keeps_one_row_per_observation_sorted():
    rows = [(2, _ts(1, 0), 55.5, 12.0), (1, _ts(3, 0), 55.5, 12.0), (1, _ts(2, 0), 55.5, 12.0)]
    keys = weather.observation_keys(_features(rows), STEP)
    joined = weather.join_weather(keys, {"era5": _cache({1: 1.0, 2: 2.0, 3: 3.0})})
    assert [(r["mmsi"], r["wind_speed_10m_ms"]) for r in joined.to_pylist()] == [
        (1, 2.0), (1, 3.0), (2, 1.0),
    ]  # fmt: skip


def test_join_by_vessel_slices_matches_a_single_join():
    # Given observations of several vessels, unsorted, some hours absent from the cache
    rows = [
        (7, _ts(2, 30), 55.5, 12.0), (2, _ts(1, 0), 55.5, 12.0), (5, _ts(4, 10), 55.5, 12.0),
        (2, _ts(3, 0), 55.5, 12.0), (7, _ts(1, 5), 55.5, 12.0), (1, _ts(2, 0), 55.5, 12.0),
    ]  # fmt: skip
    keys = weather.observation_keys(_features(rows), STEP)
    caches = {"era5": _cache({1: 1.0, 2: 2.0, 3: 3.0})}
    single = weather.join_weather(keys, caches)

    # When the join runs on slices of at most two observations
    sliced = weather.join_weather(keys, caches, max_rows=2)

    # Then rows, order and schema are the same
    assert sliced.to_pylist() == single.to_pylist()
    assert sliced.schema == single.schema


def test_cells_are_rounded_to_the_grid():
    keys = weather.observation_keys(_features([(1, _ts(0, 0), 55.6, 12.13)]), STEP)
    assert weather.cells_of(keys) == [(222, 49)]


def test_recent_all_null_hours_are_not_cached_but_old_ones_are():
    fetched = _ts(0, 0)
    old, recent = int(fetched.timestamp()) // 3600 - 30 * 24, int(fetched.timestamp()) // 3600 - 24
    table = pa.table(
        {
            "cell_i": [1, 1, 1], "cell_j": [1, 1, 1], "hour": [old, recent, recent - 1],
            "grid_latitude": [0.0] * 3, "grid_longitude": [0.0] * 3,
            **{c: [None, None, None] for c in weather.ERA5.variables.values()},
            "fetched_at": [fetched] * 3,
        },
        schema=weather.cache_schema(weather.ERA5),
    )  # fmt: skip
    table = table.set_column(5, "wind_speed_10m_ms", pa.array([None, None, 4.0], pa.float64()))
    kept = weather.drop_unpublished(table, weather.ERA5, lag_days=10)
    assert sorted(kept["hour"].to_pylist()) == [old, recent - 1]


def test_stale_cells_reports_uncached_and_incomplete_cells():
    cache = _cache({h: 1.0 for h in range(24)}, cell=(1, 1))
    cache = pa.concat_tables([cache, _cache({0: 1.0}, cell=(2, 2))])
    stale = weather.stale_cells(cache, [(1, 1), (2, 2), (3, 3)], DAY)
    base = int(_ts(0, 0).timestamp()) // 3600
    assert stale == {(2, 2): base, (3, 3): None}


@pytest.mark.parametrize(
    ("last_hour_day", "today", "expected"),
    [
        (None, date(2026, 1, 1), (date(2025, 3, 1), date(2025, 3, 31))),
        (None, date(2025, 3, 12), (date(2025, 3, 1), date(2025, 3, 12))),
        (date(2025, 3, 8), date(2025, 3, 12), (date(2025, 3, 8), date(2025, 3, 12))),
    ],
)
def test_fetch_window_covers_the_month_up_to_today(last_hour_day, today, expected):
    last_hour = None
    if last_hour_day is not None:
        last_hour = int(datetime(2025, 3, 8, 5, tzinfo=UTC).timestamp()) // 3600
    assert weather.fetch_window(DAY, last_hour, today) == expected


def test_merge_cache_replaces_refetched_hours():
    merged = weather.merge_cache(_cache({0: 1.0, 1: 1.0}), _cache({1: 9.0, 2: 9.0}))
    assert merged["wind_speed_10m_ms"].to_pylist() == [1.0, 9.0, 9.0]


def test_fetch_cells_batches_locations_and_parses_every_hour():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return weather_response(request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    cells = [(220 + k, 48) for k in range(weather.BATCH_LOCATIONS + 1)]
    table = weather.fetch_cells(client, weather.MARINE, cells, DAY, DAY, STEP)
    assert len(calls) == 2 and table.num_rows == len(cells) * 24
    assert table["wave_height_m"].to_pylist()[0] == 5.0


def test_a_refused_request_raises_a_weather_error(monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda _s: None)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: weather_response(r, 429)))
    with pytest.raises(weather.WeatherSourceError, match="429"):
        weather.fetch_cells(client, weather.ERA5, [(1, 1)], DAY, DAY, STEP)


def test_a_spent_daily_quota_raises_at_once_without_retrying(monkeypatch):
    # Given an Open-Meteo whose daily quota is spent
    monkeypatch.setattr(weather.time, "sleep", lambda _s: pytest.fail("no retry expected"))
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return weather_response(request, 429, DAY_LIMIT)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    # When cells are fetched / Then the quota error is raised after a single request
    with pytest.raises(weather.WeatherQuotaError, match="Daily"):
        weather.fetch_cells(client, weather.ERA5, [(1, 1)], DAY, DAY, STEP)
    assert len(calls) == 1


def test_in_bbox_keeps_the_positions_inside_and_drops_null_ones():
    table = pa.table({"latitude": [55.0, 60.0, None, 53.5], "longitude": [12.0, 12.0, 12.0, 3.0]})
    mask = weather.in_bbox(table, (3.0, 53.5, 17.0, 59.0))
    assert mask.to_pylist() == [True, False, False, True]


@pytest.mark.parametrize("api_url", ["", None])
def test_served_by_keeps_the_public_api_without_url(api_url):
    assert weather.served_by(weather.MARINE, api_url) is weather.MARINE


def test_served_by_moves_the_source_to_another_server_with_the_same_path():
    source = weather.served_by(weather.ERA5, "http://open-meteo:8080/")
    assert source.url == "http://open-meteo:8080/v1/archive"
    assert source.params == weather.ERA5.params and source.variables == weather.ERA5.variables
