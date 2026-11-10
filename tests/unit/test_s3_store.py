from datetime import UTC, datetime
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from pyarrow import fs

from libs.ais_common.schemas import AISPosition
from storage.s3_parquet import S3ParquetStore, s3_connection_options


def _position(hour: int) -> AISPosition:
    """Build a minimal valid AIS position observed at the given hour.

    Args:
        hour: Hour of day (UTC) of the observation.

    Returns:
        The AIS position.
    """
    return AISPosition(
        source="aisstream",
        observed_at=datetime(2026, 11, 10, hour, 15, tzinfo=UTC),
        mmsi=227000000,
        latitude=43.3,
        longitude=5.37,
    )


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("http://minio:9000", {"endpoint_override": "minio:9000", "scheme": "http"}),
        ("https://s3.example.com", {"endpoint_override": "s3.example.com", "scheme": "https"}),
        ("http://localhost:9000", {"endpoint_override": "localhost:9000", "scheme": "http"}),
        (None, {}),
        ("", {}),
    ],
)
def test_s3_connection_options_use_any_configured_endpoint(
    endpoint: str | None, expected: dict[str, str]
) -> None:
    # Given / When an endpoint from S3_ENDPOINT_URL
    options = s3_connection_options(endpoint)

    # Then it overrides the AWS endpoint whatever its host, and AWS is used without it
    assert options == expected


async def test_append_batch_writes_one_object_per_hour_under_bucket_prefix(
    tmp_path: Path,
) -> None:
    # Given a store backed by a local filesystem standing in for the bucket
    # (unlike S3, a local filesystem needs the partition directories to exist)
    filesystem = fs.SubTreeFileSystem(str(tmp_path), fs.LocalFileSystem())
    for hour in (8, 9):
        (tmp_path / f"ais/bronze/year=2026/month=11/day=10/hour={hour:02d}").mkdir(parents=True)
    store = S3ParquetStore(bucket="ais", prefix="bronze", filesystem=filesystem)

    # When appending a batch spanning two hours
    await store.append_batch([_position(hour=8), _position(hour=8), _position(hour=9)])

    # Then each hour partition holds its own rows
    rows_by_hour = {}
    for hour in (8, 9):
        directory = tmp_path / f"ais/bronze/year=2026/month=11/day=10/hour={hour:02d}"
        files = list(directory.glob("*.parquet"))
        assert len(files) == 1
        rows_by_hour[hour] = pq.read_table(files[0]).num_rows
    assert rows_by_hour == {8: 2, 9: 1}
