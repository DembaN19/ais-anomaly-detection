from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from libs.ais_common.schemas import AISPosition
from services.stream_processor.src.ais_processor.config import Settings
from storage.arrow_table import AIS_POSITION_SCHEMA, to_arrow_table
from storage.local_parquet import LocalParquetStore


def _position(hour: int, mmsi: int = 227000000) -> AISPosition:
    """Build a minimal valid AIS position observed at the given hour.

    Args:
        hour: Hour of day (UTC) of the observation.
        mmsi: Vessel identifier.

    Returns:
        The AIS position.
    """
    return AISPosition(
        source="aisstream",
        observed_at=datetime(2026, 11, 10, hour, 15, tzinfo=UTC),
        mmsi=mmsi,
        latitude=43.3,
        longitude=5.37,
    )


def test_settings_expose_bronze_consumer_group() -> None:
    # Given / When the default settings
    settings = Settings(_env_file=None)

    # Then the bronze writer has its own consumer group
    assert settings.kafka_group_bronze == "ais-bronze-writer"


def test_to_arrow_table_converts_uuid_event_id_to_string() -> None:
    # Given a position whose event_id is a uuid.UUID
    event = _position(hour=8)

    # When converting it to an Arrow table
    table = to_arrow_table([event])

    # Then the event_id is stored as its string form
    assert table.column("event_id").to_pylist() == [str(event.event_id)]


def test_to_arrow_table_keeps_typed_columns_when_optional_fields_are_null() -> None:
    # Given a position with every optional field left empty
    event = _position(hour=8)

    # When converting it to an Arrow table
    table = to_arrow_table([event])

    # Then the schema stays stable instead of inferring the null type
    assert table.schema.equals(AIS_POSITION_SCHEMA)
    assert table.schema.field("eta").type == pa.timestamp("us", tz="UTC")


async def test_append_batch_persists_one_file_per_hour_partition(tmp_path: Path) -> None:
    # Given a batch spanning two observation hours
    events = [_position(hour=8), _position(hour=8, mmsi=228000000), _position(hour=9)]
    store = LocalParquetStore(str(tmp_path))

    # When appending it
    await store.append_batch(events)

    # Then every event is readable back from its hour partition
    rows_by_hour = {}
    for hour in (8, 9):
        directory = tmp_path / f"year=2026/month=11/day=10/hour={hour:02d}"
        files = list(directory.glob("*.parquet"))
        assert len(files) == 1
        rows_by_hour[hour] = pq.read_table(files[0]).num_rows
    assert rows_by_hour == {8: 2, 9: 1}


async def test_append_batch_leaves_no_temporary_file(tmp_path: Path) -> None:
    # Given a store and a single event
    store = LocalParquetStore(str(tmp_path))

    # When appending it
    await store.append_batch([_position(hour=8)])

    # Then only final parquet files remain
    leftovers = [p for p in tmp_path.rglob("*") if p.is_file() and p.suffix != ".parquet"]
    assert leftovers == []


async def test_append_batch_ignores_empty_batch(tmp_path: Path) -> None:
    # Given an empty batch
    store = LocalParquetStore(str(tmp_path))

    # When appending it
    await store.append_batch([])

    # Then nothing is written
    assert list(tmp_path.rglob("*.parquet")) == []
