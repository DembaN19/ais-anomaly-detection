import io
import zipfile
from datetime import date, timedelta

import httpx
import pyarrow.parquet as pq
import pytest
import sqlalchemy as sa

from services.dma_pipeline.src.ais_dma import pipeline, serving, source
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import exists, open_store
from services.dma_pipeline.src.ais_dma.layout import bronze_key, gold_key, silver_key
from services.dma_pipeline.src.ais_dma.manifest import Manifest, to_sync_url

HEADER = (
    "# Timestamp,Type of mobile,MMSI,Latitude,Longitude,Navigational status,ROT,SOG,COG,"
    "Heading,IMO,Callsign,Name,Ship type,Cargo type,Width,Length,"
    "Type of position fixing device,Draught,Destination,ETA,Data source type,A,B,C,D"
)
START = date(2025, 3, 1)
IMOS = {219000002: 9321483}  # a valid IMO of its own, so no two vessels share one


def _csv(day: date, rows: list[tuple[str, int, float, str, str]] | None = None) -> bytes:
    """rows: (hh:mm:ss, mmsi, latitude, name, mobile type); default is the standard day."""

    def row(hms: str, mmsi: int, lat: float, name: str = "TEST", mobile: str = "Class A") -> str:
        return (
            f"{day:%d/%m/%Y} {hms},{mobile},{mmsi},{lat},12.0,Under way using engine,0.0,5.0,"
            f"90.0,90,{IMOS.get(mmsi, 9074729)},OXAB,{name},Cargo,,20,150,GPS,8.5,HAMBURG,,AIS,"
            f"10,140,5,15"
        )

    if rows is not None:
        return "\n".join([HEADER, *(row(*r) for r in rows)]).encode()

    lines = [
        HEADER,
        row("00:20:00", 219000001, 55.0),
        row("23:50:00", 219000001, 55.1),
        row("12:00:00", 219000002, 56.0),
        row("12:00:00", 2190000, 56.0, mobile="Base Station"),
    ]
    return "\n".join(lines).encode()


def _zip(day: date, csv_bytes: bytes | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"aisdk-{day:%Y-%m-%d}.csv", csv_bytes or _csv(day))
    return buffer.getvalue()


class Server:
    """Fake DMA server: serves the days in ``available`` and counts the requests."""

    def __init__(self, available: set[date]):
        self.available = available
        self.requests: list[str] = []
        self.payload_override: dict[date, httpx.Response] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path)
        day = date.fromisoformat(request.url.path.rsplit("aisdk-", 1)[1][:10])
        if day in self.payload_override:
            return self.payload_override[day]
        if day not in self.available:
            return httpx.Response(404)
        return httpx.Response(200, content=_zip(day))


@pytest.fixture
def server():
    return Server({START + timedelta(days=i) for i in range(3)})


@pytest.fixture
def ctx(tmp_path, server):
    settings = DmaSettings(
        base_url="http://dma.test/data",
        start_date=START,
        backend="local",
        storage_uri=str(tmp_path / "store"),
        database_url=f"sqlite:///{tmp_path / 'm.db'}",
        tmp_dir=str(tmp_path),
    )
    filesystem, root = open_store(settings.backend, settings.storage_uri)
    engine = sa.create_engine(settings.database_url)
    manifest = Manifest(engine)
    manifest.ensure()
    client = httpx.Client(transport=httpx.MockTransport(server))
    return pipeline.Context(settings, filesystem, root, manifest, engine, client)


def _status(ctx, day):
    row = ctx.manifest.get(day)
    return [row[f"{layer}_status"] for layer in ("bronze", "silver", "gold", "events", "load")]


def test_process_day_runs_every_layer_and_records_the_manifest(ctx):
    outcome = pipeline.process_day(ctx, START)
    assert set(outcome.values()) == {"ran"}
    row = ctx.manifest.get(START)
    assert _status(ctx, START) == ["ok"] * 5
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
    assert _status(ctx, later) == ["ok", "ok", "failed", "pending", "pending"]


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
        200, content=_zip(START)[:50], headers={"content-length": "5000"}
    )
    with pytest.raises(source.SourceError, match="expected"):
        pipeline.process_day(ctx, START)


def test_force_redoes_every_layer(ctx):
    pipeline.process_day(ctx, START)
    assert set(pipeline.process_day(ctx, START, force=True).values()) == {"ran"}


def test_archive_url_requires_a_configured_base():
    with pytest.raises(source.SourceError, match="DMA_BASE_URL"):
        source.archive_url(DmaSettings(), START)
    settings = DmaSettings(base_url="http://x/y/")
    assert source.archive_url(settings, START) == "http://x/y/aisdk-2025-03-01.zip"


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
    monkeypatch.setenv("DMA_START_DATE", "2025-02-01")
    monkeypatch.setenv("DMA_GAP_THRESHOLD_SECONDS", "1800")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h/db")
    settings = DmaSettings.from_env()
    assert settings.base_url == "http://dma.test/" and settings.start_date == date(2025, 2, 1)
    assert settings.gap_threshold_s == 1800 and settings.backend == "minio"


def test_silver_partition_is_written_where_the_layout_says(ctx):
    pipeline.process_day(ctx, START)
    assert ctx.filesystem.get_file_info(silver_key(ctx.root, START)).size > 0


def test_a_vessel_absent_for_days_gives_a_dark_event_and_an_identity_change(ctx, server):
    day2, day3 = START + timedelta(days=1), START + timedelta(days=2)
    server.payload_override[day2] = httpx.Response(
        200, content=_zip(day2, _csv(day2, [("12:00:00", 219000002, 56.0, "TEST", "Class A")]))
    )
    server.payload_override[day3] = httpx.Response(
        200, content=_zip(day3, _csv(day3, [("05:00:00", 219000001, 55.2, "RENAMED", "Class A")]))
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
