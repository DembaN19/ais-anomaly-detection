import time
import zipfile
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import httpx
import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest
import sqlalchemy as sa
from dma_fakes import DAY_LIMIT, START, make_csv, make_zip

from services.dma_pipeline.src.ais_dma import pipeline, serving, source, weather
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import exists, read_parquet
from services.dma_pipeline.src.ais_dma.layout import (
    bronze_key,
    gold_key,
    gold_weather_key,
    silver_key,
    vessel_hour_key,
)
from services.dma_pipeline.src.ais_dma.manifest import Manifest, to_sync_url


def _status(ctx, day):
    row = ctx.manifest.get(day)
    layers = ("bronze", "silver", "gold", "events", "weather", "features", "score", "load")
    return [row[f"{layer}_status"] for layer in layers]


def test_process_day_runs_every_layer_and_records_the_manifest(ctx):
    outcome = pipeline.process_day(ctx, START)
    assert set(outcome.values()) == {"ran"}
    row = ctx.manifest.get(START)
    assert _status(ctx, START) == ["ok"] * 6 + ["disabled", "ok"]  # no model pinned
    assert row["rows_read"] == 4 and row["rows_silver"] == 4 and row["rows_gold"] == 3
    assert row["events_status"] == "ok" and row["rows_events"] == 1  # one AIS gap
    assert len(row["sha256"]) == 64 and row["size_bytes"] > 0
    with ctx.engine.connect() as conn:
        count = conn.execute(sa.text("select count(*) from gold_vessel_day")).scalar()
    assert count == 2  # two vessels; the base station is not a vessel row


def test_rerun_skips_everything_and_does_not_download_again(ctx, server):
    pipeline.process_day(ctx, START)
    requests = len(server.requests)
    assert set(pipeline.process_day(ctx, START).values()) == {"skipped"}
    assert len(server.requests) == requests


def test_missing_output_is_rebuilt_even_if_manifest_says_ok(ctx):
    pipeline.process_day(ctx, START)
    ctx.filesystem.delete_file(gold_key(ctx.root, START))
    outcome = pipeline.process_day(ctx, START)
    assert outcome == {
        "bronze": "skipped",
        "silver": "skipped",
        "gold": "ran",
        "events": "ran",
        "weather": "ran",
        "features": "ran",
        "score": "ran",
        "load": "ran",
    }


def test_backfill_carries_the_last_message_across_midnight(ctx):
    result = pipeline.backfill(ctx, START, START + timedelta(days=2))
    assert len(result["done"]) == 3 and not result["failed"]
    second = START + timedelta(days=1)
    with ctx.filesystem.open_input_file(gold_key(ctx.root, second)) as source_file:
        rows = pq.read_table(source_file).to_pylist()
    first = next(r for r in rows if r["mmsi"] == 219000001 and r["ts_utc"].hour == 0)
    assert first["has_previous"] and first["dt_prev_s"] == 30 * 60  # 23:50 -> 00:20


def test_backfill_stops_at_a_failure_then_resumes(ctx, server):
    server.available = {START, START + timedelta(days=2)}  # day 2 is missing
    result = pipeline.backfill(ctx, START, START + timedelta(days=2))
    assert result["done"] == [START] and result["failed"] == [START + timedelta(days=1)]
    failed = ctx.manifest.get(START + timedelta(days=1))
    assert failed["bronze_status"] == "failed" and "404" in failed["last_error"]
    assert failed["attempts"] == 1

    server.available.add(START + timedelta(days=1))
    result = pipeline.backfill(ctx, START, START + timedelta(days=2))
    assert result["skipped"] == [START]
    assert result["done"] == [START + timedelta(days=1), START + timedelta(days=2)]
    assert ctx.manifest.get(START + timedelta(days=1))["last_error"] is None


def test_gold_needs_the_state_left_by_the_previous_day(ctx):
    later = START + timedelta(days=1)
    with pytest.raises(pipeline.MissingPredecessorError):
        pipeline.process_day(ctx, later)
    assert _status(ctx, later) == ["ok", "ok", "failed"] + ["pending"] * 5


def test_daily_refuses_to_run_past_a_hole_then_works_after_backfill(ctx):
    target = START + timedelta(days=2)
    with pytest.raises(pipeline.ContinuityError):
        pipeline.daily(ctx, target)
    assert ctx.manifest.get(target) is None  # nothing was processed
    pipeline.backfill(ctx, START, START + timedelta(days=1))
    assert set(pipeline.daily(ctx, target).values()) == {"ran"}
    assert ctx.manifest.first_gap(START, target) is None


def test_corrupt_archive_is_rejected_and_never_stored(ctx, server):
    server.payload_override[START] = httpx.Response(200, content=b"not a zip")
    with pytest.raises(source.SourceError, match="not a ZIP"):
        pipeline.process_day(ctx, START)
    assert _status(ctx, START)[0] == "failed"
    assert not exists(ctx.filesystem, bronze_key(ctx.root, START))


def test_truncated_download_is_rejected(ctx, server):
    server.payload_override[START] = httpx.Response(
        200, content=make_zip(START)[:50], headers={"content-length": "5000"}
    )
    with pytest.raises(source.SourceError, match="expected"):
        pipeline.process_day(ctx, START)


def test_force_redoes_every_layer(ctx):
    pipeline.process_day(ctx, START)
    assert set(pipeline.process_day(ctx, START, force=True).values()) == {"ran"}


def test_one_process_per_group_completes_the_day_like_a_single_run(ctx):
    # Given a day never processed
    outcome = {}

    # When each call runs one group of layers, in order
    for group in range(len(pipeline.STEP_GROUPS)):
        outcome.update(pipeline.process_day(ctx, START, group=group))

    # Then the day is complete exactly as after a single run
    assert outcome == dict.fromkeys(pipeline.STEP_ORDER, "ran")
    assert _status(ctx, START) == ["ok"] * 6 + ["disabled", "ok"]
    with ctx.engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from gold_vessel_day")).scalar() == 2


def test_a_group_that_ran_sends_the_later_layers_back_to_pending(ctx):
    # Given a complete day
    pipeline.process_day(ctx, START)

    # When its first group is redone on its own
    outcome = pipeline.process_day(ctx, START, force=True, group=0)

    # Then the processes of the later groups see their layers as still to do
    assert outcome == {"bronze": "ran", "silver": "ran"}
    assert _status(ctx, START) == ["ok", "ok"] + ["pending"] * 6
    assert pipeline.process_day(ctx, START, group=1) == {"gold": "ran"}


def test_partial_weather_runs_once_per_group_and_the_later_groups_still_run(
    ctx, server, monkeypatch
):
    # Given a weather source that refuses every request
    monkeypatch.setattr(weather.time, "sleep", lambda _s: None)
    server.weather_status = 429
    weather_group = next(i for i, group in enumerate(pipeline.STEP_GROUPS) if "weather" in group)

    # When the day is processed one group per call
    outcomes = [
        pipeline.process_day(ctx, START, group=group) for group in range(len(pipeline.STEP_GROUPS))
    ]

    # Then the weather is partial but every later layer ran
    assert outcomes[weather_group] == {"weather": "ran"}
    assert ctx.manifest.get(START)["weather_status"] == "partial"
    assert _status(ctx, START)[5:] == ["ok", "disabled", "ok"]


def test_backfill_skips_a_complete_day_without_calling_the_day_runner(ctx):
    pipeline.process_day(ctx, START)

    def must_not_run(*_args: object) -> dict[str, str]:
        raise AssertionError("a complete day was processed again")

    result = pipeline.backfill(ctx, START, START, run_day=must_not_run)
    assert result["skipped"] == [START]


def test_archive_url_requires_a_base():
    with pytest.raises(source.SourceError, match="DMA_BASE_URL"):
        source.archive_url(DmaSettings(base_url=""), START)
    settings = DmaSettings(base_url="http://x/y/")
    assert source.archive_url(settings, START) == "http://x/y/aisdk-2025-03-01.zip"


@pytest.mark.parametrize(
    ("day", "path"),
    [
        (date(2025, 1, 1), "2025/aisdk-2025-01-01.zip"),
        (date(2025, 2, 26), "2025/aisdk-2025-02-26.zip"),
        (date(2025, 2, 27), "aisdk-2025-02-27.zip"),
    ],
)
def test_archive_url_uses_the_year_prefix_up_to_the_verified_switch(day, path):
    assert source.archive_url(DmaSettings(), day) == f"{DmaSettings().base_url}/{path}"


def test_zip_is_not_kept_and_the_scratch_directory_is_emptied(ctx, tmp_path):
    pipeline.process_day(ctx, START)
    assert not exists(ctx.filesystem, bronze_key(ctx.root, START))
    assert not list(tmp_path.glob("dma-*"))
    row = ctx.manifest.get(START)
    assert row["etag"] == '"etag-1"' and row["crc64nvme"] == "crc=="


def test_zip_is_stored_when_keep_archives_is_set(ctx):
    ctx.settings = replace(ctx.settings, keep_archives=True)
    pipeline.process_day(ctx, START)
    assert exists(ctx.filesystem, bronze_key(ctx.root, START))


def test_rebuilding_silver_downloads_again_and_checks_the_sha256(ctx, server):
    pipeline.process_day(ctx, START)
    ctx.filesystem.delete_file(silver_key(ctx.root, START))
    before = len(server.requests)
    outcome = pipeline.process_day(ctx, START)
    assert outcome["bronze"] == "skipped" and outcome["silver"] == "ran"
    assert len(server.requests) == before + 1

    ctx.filesystem.delete_file(silver_key(ctx.root, START))
    server.payload_override[START] = httpx.Response(
        200, content=make_zip(START, make_csv(START, []))
    )
    with pytest.raises(source.SourceError, match="differs from the manifest"):
        pipeline.process_day(ctx, START)


def test_ensure_adds_the_columns_missing_from_an_older_manifest(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as conn:
        conn.execute(sa.text("create table dma_ingestion_manifest (day date primary key)"))
        conn.execute(sa.text("insert into dma_ingestion_manifest values ('2025-03-01')"))
    manifest = Manifest(engine)
    manifest.ensure()
    row = manifest.get(START)
    assert row["events_status"] == "pending" and row["etag"] is None and row["attempts"] == 0


def test_verify_reports_status_and_size(server):
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, headers={"content-length": "123"})
        )
    )
    info = source.head(client, "http://x/a.zip")
    assert info["status"] == 200 and info["size_bytes"] == 123


def test_manifest_first_gap_and_counts(tmp_path):
    manifest = Manifest(sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}"))
    manifest.ensure()
    for offset in (0, 1, 3):
        manifest.mark(START + timedelta(days=offset), gold_status="ok", load_status="ok")
    assert manifest.first_gap(START, START + timedelta(days=3)) == START + timedelta(days=2)
    assert manifest.first_gap(START, START + timedelta(days=1)) is None
    assert manifest.first_gap(START, START - timedelta(days=1)) is None
    manifest.mark(START, failed=True, last_error="x")
    manifest.mark(START, failed=True)
    assert manifest.get(START)["attempts"] == 2


def test_replace_day_is_idempotent(tmp_path):
    from services.dma_pipeline.src.ais_dma import gold

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    table = gold.VESSEL_DAY_SCHEMA.empty_table()
    assert serving.replace_day(engine, START, table) == 0
    assert serving.replace_day(engine, START, table) == 0


def test_to_sync_url_swaps_the_async_driver():
    assert to_sync_url("postgresql+asyncpg://u:p@h/db") == "postgresql+psycopg2://u:p@h/db"


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("DMA_BASE_URL", "http://dma.test/")
    monkeypatch.setenv("DMA_ALLOW_HTTP", "true")
    monkeypatch.setenv("DMA_START_DATE", "2025-02-01")
    monkeypatch.setenv("DMA_GAP_THRESHOLD_SECONDS", "1800")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/db")
    settings = DmaSettings.from_env()
    assert settings.base_url == "http://dma.test/" and settings.start_date == date(2025, 2, 1)
    assert settings.gap_threshold_s == 1800 and settings.backend == "minio"


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, (2.5, 53.0, 17.5, 59.5)), ("", None), ("1,2,3,4", (1.0, 2.0, 3.0, 4.0))],
)
def test_weather_bbox_from_env(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("DMA_WEATHER_BBOX", raising=False)
    else:
        monkeypatch.setenv("DMA_WEATHER_BBOX", value)
    assert DmaSettings.from_env().weather_bbox == expected


@pytest.mark.parametrize(
    ("value", "expected"), [(None, ""), ("http://open-meteo:8080", "http://open-meteo:8080")]
)
def test_weather_api_url_from_env(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("DMA_WEATHER_API_URL", raising=False)
    else:
        monkeypatch.setenv("DMA_WEATHER_API_URL", value)
    assert DmaSettings.from_env().weather_api_url == expected


def test_weather_bbox_needs_four_numbers(monkeypatch):
    monkeypatch.setenv("DMA_WEATHER_BBOX", "1,2,3")
    with pytest.raises(ValueError, match="4 numbers"):
        DmaSettings.from_env()


def test_silver_partition_is_written_where_the_layout_says(ctx):
    pipeline.process_day(ctx, START)
    assert ctx.filesystem.get_file_info(silver_key(ctx.root, START)).size > 0


def test_a_vessel_absent_for_days_gives_a_dark_event_and_an_identity_change(ctx, server):
    day2, day3 = START + timedelta(days=1), START + timedelta(days=2)
    server.payload_override[day2] = httpx.Response(
        200,
        content=make_zip(day2, make_csv(day2, [("12:00:00", 219000002, 56.0, "TEST", "Class A")])),
    )
    server.payload_override[day3] = httpx.Response(
        200,
        content=make_zip(
            day3, make_csv(day3, [("05:00:00", 219000001, 55.2, "RENAMED", "Class A")])
        ),
    )
    result = pipeline.backfill(ctx, START, day3)
    assert len(result["done"]) == 3 and not result["failed"]

    with ctx.engine.connect() as conn:
        dark = conn.execute(
            sa.text(
                "select mmsi, duration_s, spans_day_boundary from dark_events where day = :day"
            ),
            {"day": day3},
        ).all()
        identity = conn.execute(
            sa.text("select mmsi, event_type, field, old_value, new_value from identity_events")
        ).all()
    # Silent from 23:50 on day 1 to 05:00 on day 3: 29 h 10 min, found thanks to the state.
    assert dark == [(219000001, 29 * 3600 + 10 * 60, True)]
    assert identity == [(219000001, "changed", "name", "TEST", "RENAMED")]
    assert ctx.manifest.get(day3)["rows_events"] == 2


def test_events_are_replaced_not_duplicated_when_a_day_is_replayed(ctx):
    pipeline.process_day(ctx, START)
    pipeline.process_day(ctx, START, force=True)
    with ctx.engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from dark_events")).scalar() == 1
        assert conn.execute(sa.text("select count(*) from gold_vessel_day")).scalar() == 2


def test_weather_is_joined_and_cached_per_month(ctx, server):
    pipeline.process_day(ctx, START)
    joined = read_parquet(ctx.filesystem, gold_weather_key(ctx.root, START))
    assert joined.num_rows == ctx.manifest.get(START)["rows_gold"]
    assert not any(joined["era5_missing"].to_pylist())
    assert set(joined["wave_height_m"].to_pylist()) == {5.0}
    assert ctx.manifest.get(START)["weather_status"] == "ok"
    asked = len(server.weather_requests)
    assert asked == 2  # one request per source for the whole month
    pipeline.process_day(ctx, START + timedelta(days=1))
    assert len(server.weather_requests) == asked  # same cells, month already cached


def test_refused_weather_gives_a_partial_day_that_daily_re_enriches(ctx, server, monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda _s: None)
    server.weather_status = 429
    pipeline.backfill(ctx, START, START + timedelta(days=1))
    assert ctx.manifest.get(START)["weather_status"] == "partial"
    assert ctx.manifest.get(START)["load_status"] == "ok"  # the day is usable meanwhile
    assert ctx.manifest.first_gap(START, START + timedelta(days=1)) is None

    server.weather_status = 200
    pipeline.daily(ctx, START + timedelta(days=2))
    assert ctx.manifest.get(START)["weather_status"] == "ok"
    joined = read_parquet(ctx.filesystem, gold_weather_key(ctx.root, START))
    assert not any(joined["marine_missing"].to_pylist())


def test_a_spent_weather_quota_fails_the_day_instead_of_a_final_partial(ctx, server):
    # Given an Open-Meteo whose daily quota is spent
    server.weather_status, server.weather_reason = 429, DAY_LIMIT
    # When the day is processed
    with pytest.raises(weather.WeatherQuotaError):
        pipeline.process_day(ctx, START)
    # Then the weather is failed, so the backfill stops and retries it later
    assert ctx.manifest.get(START)["weather_status"] == "failed"
    assert "Daily API request limit" in ctx.manifest.get(START)["last_error"]


def test_weather_is_asked_and_counted_only_inside_the_bbox(ctx, server):
    # Given a bbox that covers the vessel at 55 N but not the one at 56 N
    ctx.settings = replace(ctx.settings, weather_bbox=(3.0, 53.5, 17.0, 55.5))
    # When the day is processed
    pipeline.process_day(ctx, START)
    # Then only the cells of the zone are asked, and the day is complete
    latitudes = ",".join(url.params["latitude"] for url in server.weather_requests)
    asked = {float(lat) for lat in latitudes.split(",")}
    assert asked and max(asked) <= 55.5
    assert ctx.manifest.get(START)["weather_status"] == "ok"
    joined = read_parquet(ctx.filesystem, gold_weather_key(ctx.root, START))
    outside = joined.filter(pc.greater(joined["latitude"], 55.5))
    assert outside.num_rows and all(outside["era5_missing"].to_pylist())


def test_cache_only_weather_joins_the_cache_without_asking(ctx, server):
    # Given a month whose weather is cached
    pipeline.process_day(ctx, START)
    asked = len(server.weather_requests)
    # When a day is replayed in cache-only mode while the service refuses everything
    server.weather_status, server.weather_reason = 429, DAY_LIMIT
    ctx.settings = replace(ctx.settings, weather_cache_only=True)
    pipeline.process_day(ctx, START, force=True)
    # Then nothing is asked and the day gets the cached values
    assert len(server.weather_requests) == asked
    assert ctx.manifest.get(START)["weather_status"] == "ok"


def test_weather_is_asked_to_the_configured_open_meteo_server(ctx, server):
    # Given a self-hosted Open-Meteo server
    ctx.settings = replace(ctx.settings, weather_api_url="http://open-meteo:8080/")
    # When a day is processed
    pipeline.process_day(ctx, START)
    # Then every weather request goes to it, on the public API paths
    assert {(url.host, url.port) for url in server.weather_requests} == {("open-meteo", 8080)}
    assert {url.path for url in server.weather_requests} == {"/v1/archive", "/v1/marine"}
    assert ctx.manifest.get(START)["weather_status"] == "ok"


def test_weather_can_be_disabled(ctx, server):
    ctx.settings = replace(ctx.settings, weather_sources=())
    pipeline.process_day(ctx, START)
    assert ctx.manifest.get(START)["weather_status"] == "disabled"
    assert not server.weather_requests
    assert pipeline.process_day(ctx, START)["weather"] == "skipped"


@pytest.fixture
def lean(ctx):
    ctx.settings = replace(ctx.settings, keep_detail=False)
    return ctx


def test_complete_day_keeps_only_the_compact_outputs(lean):
    pipeline.process_day(lean, START)
    for key in (silver_key, gold_key, gold_weather_key):
        assert not exists(lean.filesystem, key(lean.root, START))
    assert exists(lean.filesystem, vessel_hour_key(lean.root, START))
    assert lean.manifest.get(START)["detail_status"] == "purged"
    assert set(pipeline.process_day(lean, START).values()) == {"skipped"}
    pipeline.process_day(lean, START + timedelta(days=1))  # next day only needs the states


def test_rescoring_a_purged_day_does_not_download_again(lean, server):
    pipeline.process_day(lean, START)
    before = len(server.requests)
    pipeline.rescore(lean, START, START)
    assert len(server.requests) == before


def test_recomputing_a_detail_layer_of_a_purged_day_replays_it_from_the_archive(lean, server):
    pipeline.process_day(lean, START)
    lean.manifest.mark(START, features_status="pending")
    before = len(server.requests)
    outcome = pipeline.process_day(lean, START)
    assert len(server.requests) == before + 1 and outcome["silver"] == "ran"
    assert lean.manifest.get(START)["detail_status"] == "purged"


def test_a_day_with_partial_weather_keeps_its_detail(lean, server, monkeypatch):
    monkeypatch.setattr(weather.time, "sleep", lambda _s: None)
    server.weather_status = 429
    pipeline.process_day(lean, START)
    assert lean.manifest.get(START)["detail_status"] == "kept"
    assert exists(lean.filesystem, gold_key(lean.root, START))


def test_an_old_day_with_partial_weather_is_final_and_purged(lean, server, monkeypatch):
    # Given a day older than the window in which the daily run completes the weather
    monkeypatch.setattr(weather.time, "sleep", lambda _s: None)
    lean.today = START + timedelta(days=lean.settings.weather_refresh_days + 1)
    server.weather_status = 429

    # When it is processed and its weather stays partial
    pipeline.process_day(lean, START)

    # Then its detail is purged like a complete day's, and it is not redone
    record = lean.manifest.get(START)
    assert record["weather_status"] == "partial" and record["detail_status"] == "purged"
    for key in (silver_key, gold_key, gold_weather_key):
        assert not exists(lean.filesystem, key(lean.root, START))
    assert pipeline.is_complete(lean, START)
    asked = len(server.weather_requests)
    assert set(pipeline.process_day(lean, START).values()) == {"skipped"}
    assert len(server.weather_requests) == asked


def test_fake_archive_is_identical_whatever_the_time_it_is_built(monkeypatch):
    """Given two builds of the same day's archive, when the clock moved between them,
    then the bytes (and so the SHA-256 the manifest checks) are identical."""
    first = make_zip(START)
    later = time.time() + 3600
    monkeypatch.setattr(time, "time", lambda: later)
    assert make_zip(START) == first


@pytest.mark.parametrize(
    ("url", "allow", "accepted"),
    [("https://x/y", None, True), ("http://x/y", None, False), ("http://x/y", "true", True)],
    ids=["https", "http-refused", "http-allowed-for-tests"],
)
def test_the_archive_url_must_be_https_unless_allowed(
    monkeypatch: pytest.MonkeyPatch, url: str, allow: str | None, accepted: bool
) -> None:
    # Given an archive URL and maybe the test escape hatch
    monkeypatch.setenv("DMA_BASE_URL", url)
    if allow:
        monkeypatch.setenv("DMA_ALLOW_HTTP", allow)
    # When the settings are read
    # Then clear HTTP is refused: the training data could be altered in transit
    if accepted:
        assert DmaSettings.from_env().base_url == url
    else:
        with pytest.raises(ValueError, match="https"):
            DmaSettings.from_env()


def test_a_decompression_bomb_is_refused_before_it_is_expanded(tmp_path: Path) -> None:
    # Given a small ZIP whose member expands to far more than its packed size
    path = tmp_path / "bomb.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("aisdk.csv", b"0" * 5_000_000)
    # When it is checked
    # Then it is refused on its declared sizes
    with pytest.raises(source.SourceError, match="decompression bomb"):
        source._check_zip("http://x/bomb.zip", path)
