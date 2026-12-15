import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from pyarrow import fs

from libs.ais_common.schemas import AISPosition
from storage.cold_tier import (
    COLD_FILE,
    archive,
    default_cold_root,
    due_partitions,
    list_hot_files,
    parse_partition,
)
from storage.local_parquet import LocalParquetStore

NOW = datetime(2026, 11, 12, 3, 0, tzinfo=UTC)


def _position(observed_at: datetime, mmsi: int = 227000000) -> AISPosition:
    """Build a minimal valid AIS position.

    Args:
        observed_at: Observation instant.
        mmsi: Vessel identifier.

    Returns:
        The AIS position.
    """
    return AISPosition(
        source="aisstream", observed_at=observed_at, mmsi=mmsi, latitude=12.0, longitude=43.5
    )


def _write(hot: Path, events: list[AISPosition]) -> None:
    """Persist events with the bronze writer's local store.

    Args:
        hot: Hot root directory.
        events: Positions to write.
    """
    asyncio.run(LocalParquetStore(str(hot)).append_batch(events))


@pytest.fixture
def roots(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "bronze", tmp_path / "cold"


def _archive(roots: tuple[Path, Path], codec: str = "zstd"):
    hot, cold = roots
    return archive(fs.LocalFileSystem(), hot.as_posix(), cold.as_posix(), now=NOW, codec=codec)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("ais/bronze/year=2026/month=11/day=10/hour=08", datetime(2026, 11, 10, 8, tzinfo=UTC)),
        ("year=2026/month=01/day=02/hour=23", datetime(2026, 1, 2, 23, tzinfo=UTC)),
    ],
)
def test_parse_partition_reads_the_utc_hour(key: str, expected: datetime) -> None:
    partition = parse_partition(key)

    assert partition is not None
    assert partition.start == expected


def test_parse_partition_ignores_non_partition_paths() -> None:
    assert parse_partition("ais/bronze/_tmp") is None


def test_only_hours_entirely_older_than_24h_are_due(roots: tuple[Path, Path]) -> None:
    # Given one hour ending exactly 24 h ago and one ending 23 h ago
    hot, _ = roots
    old, recent = NOW - timedelta(hours=25), NOW - timedelta(hours=24)
    _write(hot, [_position(old + timedelta(minutes=5)), _position(recent + timedelta(minutes=5))])

    # When selecting the partitions to archive
    due = due_partitions(list_hot_files(fs.LocalFileSystem(), hot.as_posix()), NOW)

    # Then only the hour that is fully past the hot window is selected
    assert [p.start for p in due] == [old]


def test_archive_merges_the_hours_of_a_day_into_one_compressed_cold_file(
    roots: tuple[Path, Path],
) -> None:
    # Given two old hours of the same day, one written by two batches
    hot, cold = roots
    hour = datetime(2026, 11, 10, 8, tzinfo=UTC)
    _write(
        hot,
        [_position(hour + timedelta(minutes=1), mmsi=227000002), _position(hour, mmsi=227000001)],
    )
    _write(hot, [_position(hour + timedelta(hours=5), mmsi=227000003)])

    # When archiving
    report = _archive(roots)

    # Then one cold file for the day holds every row, sorted by vessel, and the hot files are gone
    cold_file = cold / "year=2026/month=11/day=10" / COLD_FILE
    table = pq.read_table(cold_file)
    assert table.column("mmsi").to_pylist() == [227000001, 227000002, 227000003]
    assert pq.read_metadata(cold_file).row_group(0).column(0).compression == "ZSTD"
    assert report.rows == 3
    assert report.partitions == ["year=2026/month=11/day=10"]
    assert list(cold.rglob("*.parquet")) == [cold_file]
    assert not list(hot.rglob("*.parquet"))


def test_archive_adds_the_later_hours_of_a_day_to_its_cold_file(roots: tuple[Path, Path]) -> None:
    # Given a day whose first hour was archived by a previous run
    hot, cold = roots
    _write(hot, [_position(NOW - timedelta(hours=27), mmsi=227000001)])
    _archive(roots)
    _write(hot, [_position(NOW - timedelta(hours=26), mmsi=227000002)])

    # When the next run archives the later hour of the same day
    _archive(roots)

    # Then the day file holds both hours
    table = pq.read_table(cold / "year=2026/month=11/day=11" / COLD_FILE)
    assert sorted(table.column("mmsi").to_pylist()) == [227000001, 227000002]


def test_archive_merges_legacy_hourly_cold_files_into_their_day(roots: tuple[Path, Path]) -> None:
    # Given an hourly cold file left by the previous layout
    hot, cold = roots
    _write(cold, [_position(datetime(2026, 11, 9, 20, 5, tzinfo=UTC))])
    (legacy,) = cold.rglob("*.parquet")
    legacy.rename(legacy.with_name(COLD_FILE))

    # When archiving
    report = _archive(roots)

    # Then its rows move to the day file and the hourly file is gone
    day_file = cold / "year=2026/month=11/day=09" / COLD_FILE
    assert pq.read_table(day_file).num_rows == 1
    assert list(cold.rglob("*.parquet")) == [day_file]
    assert report.partitions == ["year=2026/month=11/day=09"]


def test_archive_is_idempotent_and_merges_late_events(roots: tuple[Path, Path]) -> None:
    # Given an hour already archived, then a late event and a replayed one for that hour
    hot, cold = roots
    hour = datetime(2026, 11, 10, 8, tzinfo=UTC)
    first = _position(hour)
    _write(hot, [first])
    _archive(roots)
    _write(hot, [_position(hour + timedelta(minutes=10), mmsi=227000005)])
    (hot / "year=2026/month=11/day=10/hour=08").mkdir(parents=True, exist_ok=True)
    _write(hot, [first])

    # When archiving again, twice
    _archive(roots)
    second = _archive(roots)

    # Then the cold file keeps each event once and the last run has nothing to do
    table = pq.read_table(cold / "year=2026/month=11/day=10" / COLD_FILE)
    assert sorted(table.column("mmsi").to_pylist()) == [227000000, 227000005]
    assert second.partitions == []


def test_archive_leaves_recent_partitions_in_hot_storage(roots: tuple[Path, Path]) -> None:
    # Given an hour still inside the hot window
    hot, cold = roots
    _write(hot, [_position(NOW - timedelta(hours=2))])

    # When archiving
    report = _archive(roots)

    # Then nothing moves
    assert report.partitions == []
    assert list(hot.rglob("*.parquet"))
    assert not cold.exists()


@pytest.mark.parametrize(("codec", "expected"), [("gzip", "GZIP"), ("brotli", "BROTLI")])
def test_archive_uses_the_requested_codec(
    roots: tuple[Path, Path], codec: str, expected: str
) -> None:
    hot, cold = roots
    _write(hot, [_position(datetime(2026, 11, 10, 8, tzinfo=UTC))])

    _archive(roots, codec=codec)

    cold_file = cold / "year=2026/month=11/day=10" / COLD_FILE
    assert pq.read_metadata(cold_file).row_group(0).column(0).compression == expected


@pytest.mark.parametrize(
    ("hot_root", "expected"), [("ais/bronze", "ais/cold"), ("/data/ais/bronze/", "/data/ais/cold")]
)
def test_default_cold_root_is_a_sibling_of_the_hot_root(hot_root: str, expected: str) -> None:
    assert default_cold_root(hot_root) == expected
