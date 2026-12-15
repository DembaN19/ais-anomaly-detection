"""Move Bronze partitions older than the hot window to cold storage.

The bronze writer appends many small zstd Parquet files per observation hour. Once an
hour is older than the hot window (24 h), nothing reads it at low latency any more: its
files are merged into the Parquet file of its day ("year=/month=/day=", one hour of the live
feed is too small to compress well), sorted and written with a high compression level, under
a sibling "cold" root, then the hot files are deleted. The hours of a day leave hot storage
over two runs: the second run merges them into the file written by the first.

Hourly cold files left by earlier versions ("…/day=DD/hour=HH/part-cold.parquet") are merged
into their day file the same way, then deleted.

Run once a day by the Airflow DAG `ais_bronze_cold_storage`:
    python -m storage.cold_tier --backend minio --uri s3://ais/bronze
"""

from __future__ import annotations

import argparse
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pyarrow import fs

from storage.s3_parquet import s3_connection_options

HOT_WINDOW = timedelta(hours=24)
COLD_FILE = "part-cold.parquet"
# Best ratios Parquet offers; zstd 19 compresses about as well as brotli 11 but reads faster.
DEFAULT_CODEC = "zstd"
DEFAULT_LEVEL = {"zstd": 19, "gzip": 9, "brotli": 11}
_PARTITION = re.compile(r"year=(\d{4})/month=(\d{2})/day=(\d{2})/hour=(\d{2})$")


@dataclass(frozen=True)
class Partition:
    """One observation-hour partition of the Bronze layer."""

    key: str
    start: datetime

    @property
    def end(self) -> datetime:
        """Instant after which no event belongs to this partition."""
        return self.start + timedelta(hours=1)

    @property
    def day_key(self) -> str:
        """Key of the day holding this hour, e.g. "year=2026/month=12/day=14"."""
        return self.key.rsplit("/hour=", 1)[0]


@dataclass
class ArchiveReport:
    """Summary of one archiving run."""

    partitions: list[str] = field(default_factory=list)  # day keys written
    rows: int = 0
    hot_bytes: int = 0
    cold_bytes: int = 0


def parse_partition(key: str) -> Partition | None:
    """Read the hour of a "year=YYYY/month=MM/day=DD/hour=HH" key.

    Args:
        key: Partition path relative to the hot root.

    Returns:
        The partition, or None when the key is not an hour partition.
    """
    match = _PARTITION.search(key)
    if not match:
        return None
    year, month, day, hour = (int(g) for g in match.groups())
    return Partition(key=match.group(0), start=datetime(year, month, day, hour, tzinfo=UTC))


def list_hot_files(filesystem: fs.FileSystem, hot_root: str) -> dict[Partition, list[fs.FileInfo]]:
    """Group the finished Parquet files of the hot root by partition.

    Args:
        filesystem: Filesystem holding the Bronze layer.
        hot_root: Root of the hot partitions, without trailing slash.

    Returns:
        The Parquet files of each partition; in-flight ".tmp" files are ignored.
    """
    selector = fs.FileSelector(hot_root, recursive=True, allow_not_found=True)
    grouped: dict[Partition, list[fs.FileInfo]] = defaultdict(list)
    for info in filesystem.get_file_info(selector):
        if info.type != fs.FileType.File or not info.path.endswith(".parquet"):
            continue
        partition = parse_partition(info.path.rsplit("/", 1)[0])
        if partition:
            grouped[partition].append(info)
    return grouped


def due_partitions(
    grouped: dict[Partition, list[fs.FileInfo]], now: datetime, hot_window: timedelta = HOT_WINDOW
) -> list[Partition]:
    """Select the partitions whose whole hour is older than the hot window.

    Args:
        grouped: Hot files by partition.
        now: Reference instant (timezone-aware).
        hot_window: How long data stays in hot storage.

    Returns:
        The partitions to archive, oldest first.
    """
    cutoff = now - hot_window
    return sorted((p for p in grouped if p.end <= cutoff), key=lambda p: p.start)


def _read_table(filesystem: fs.FileSystem, path: str) -> pa.Table:
    """Read one Parquet file of the Bronze layer.

    Args:
        filesystem: Filesystem holding the file.
        path: Path of the file.

    Returns:
        Its rows.
    """
    with filesystem.open_input_file(path) as source:
        return pq.read_table(source)


def _deduplicate(table: pa.Table) -> pa.Table:
    """Keep the first row of each event_id, sorted by vessel then time for compression.

    Args:
        table: Rows of one partition, possibly with replayed duplicates.

    Returns:
        The deduplicated, sorted table.
    """
    indices = pa.array(range(table.num_rows))
    first = (
        table.append_column("_row", indices)
        .group_by("event_id", use_threads=False)
        .aggregate([("_row", "min")])
        .column("_row_min")
    )
    return table.take(first).sort_by([("mmsi", "ascending"), ("observed_at", "ascending")])


def _write_cold(
    filesystem: fs.FileSystem, path: str, table: pa.Table, codec: str, level: int | None
) -> int:
    """Write the cold file, through a temporary name when the filesystem can rename.

    Args:
        filesystem: Filesystem of the cold root.
        path: Final path of the cold file.
        table: Rows to write.
        codec: Parquet compression codec.
        level: Compression level, None for the codec default.

    Returns:
        The size of the written file in bytes.
    """
    filesystem.create_dir(path.rsplit("/", 1)[0], recursive=True)
    # Local filesystems: write then rename so a crash never leaves a truncated cold file.
    # Object stores: a PUT is atomic, the temporary name would only cost a copy.
    is_local = isinstance(filesystem, fs.LocalFileSystem)
    target = f"{path}.tmp" if is_local else path
    with filesystem.open_output_stream(target) as sink:
        pq.write_table(table, sink, compression=codec, compression_level=level)
    if is_local:
        filesystem.move(target, path)
    return filesystem.get_file_info(path).size


def archive_day(
    filesystem: fs.FileSystem,
    cold_root: str,
    day_key: str,
    files: list[fs.FileInfo],
    codec: str = DEFAULT_CODEC,
    level: int | None = None,
) -> tuple[int, int]:
    """Merge source files into the cold file of their day, then delete them.

    A cold file already present (earlier hours of the day, late events) is merged in, so
    running twice never loses nor duplicates rows.

    Args:
        filesystem: Filesystem holding both roots.
        cold_root: Root of the cold partitions.
        day_key: The day, e.g. "year=2026/month=12/day=14".
        files: Its due hot Parquet files and its legacy hourly cold files.
        codec: Parquet compression codec (zstd, gzip, brotli).
        level: Compression level; None picks the strongest level of the codec.

    Returns:
        The number of rows and the size in bytes of the cold file.

    Raises:
        RuntimeError: If the cold file does not hold every event read from hot storage.
    """
    cold_path = f"{cold_root}/{day_key}/{COLD_FILE}"
    tables = [_read_table(filesystem, info.path) for info in files]
    if filesystem.get_file_info(cold_path).type == fs.FileType.File:
        tables.append(_read_table(filesystem, cold_path))
    merged = _deduplicate(pa.concat_tables(tables, promote_options="default"))
    size = _write_cold(filesystem, cold_path, merged, codec, level or DEFAULT_LEVEL.get(codec))

    with filesystem.open_input_file(cold_path) as source:
        written = pq.read_metadata(source).num_rows
    if written != merged.num_rows:
        raise RuntimeError(f"{cold_path}: {written} rows written, {merged.num_rows} expected")
    for info in files:
        filesystem.delete_file(info.path)
    return written, size


def archive(
    filesystem: fs.FileSystem,
    hot_root: str,
    cold_root: str,
    now: datetime,
    hot_window: timedelta = HOT_WINDOW,
    codec: str = DEFAULT_CODEC,
    level: int | None = None,
) -> ArchiveReport:
    """Archive every hot hour older than the hot window into the cold file of its day.

    Args:
        filesystem: Filesystem holding both roots.
        hot_root: Root of the hot partitions.
        cold_root: Root of the cold partitions.
        now: Reference instant (timezone-aware).
        hot_window: How long data stays in hot storage.
        codec: Parquet compression codec.
        level: Compression level; None picks the strongest level of the codec.

    Returns:
        What was archived.
    """
    report = ArchiveReport()
    grouped = list_hot_files(filesystem, hot_root)
    by_day: dict[str, list[fs.FileInfo]] = defaultdict(list)
    for partition in due_partitions(grouped, now, hot_window):
        by_day[partition.day_key].extend(grouped[partition])
    # Day files sit above the hour level, so only legacy hourly cold files match here.
    for partition, files in list_hot_files(filesystem, cold_root).items():
        by_day[partition.day_key].extend(files)
    for day_key in sorted(by_day):
        files = by_day[day_key]
        rows, size = archive_day(filesystem, cold_root, day_key, files, codec, level)
        report.partitions.append(day_key)
        report.rows += rows
        report.hot_bytes += sum(info.size for info in files)
        report.cold_bytes += size
    return report


def resolve(backend: str, uri: str) -> tuple[fs.FileSystem, str]:
    """Map STORAGE_BACKEND / STORAGE_URI to a filesystem and the hot root path.

    Args:
        backend: "local", "s3" or "minio" (same values as storage.factory.build_store).
        uri: Local directory, or "s3://bucket/prefix".

    Returns:
        The filesystem and the hot root, as a path of that filesystem.

    Raises:
        ValueError: For an unsupported backend.
    """
    backend = backend.lower()
    if backend == "local":
        return fs.LocalFileSystem(), Path(uri).resolve().as_posix()
    if backend in {"s3", "minio"}:
        endpoint = s3_connection_options(os.getenv("S3_ENDPOINT_URL"))
        return fs.S3FileSystem(**endpoint), uri.removeprefix("s3://").rstrip("/")
    raise ValueError(f"Unsupported STORAGE_BACKEND={backend!r} for cold storage")


def default_cold_root(hot_root: str) -> str:
    """Sibling "cold" root of the hot root, e.g. "ais/bronze" -> "ais/cold".

    Args:
        hot_root: Root of the hot partitions.

    Returns:
        The cold root.
    """
    parent, _, _ = hot_root.rstrip("/").rpartition("/")
    return f"{parent}/cold" if parent else "cold"


def main() -> None:
    """Command-line entry point used by the Airflow DAG."""
    parser = argparse.ArgumentParser(description="Archive Bronze partitions to cold storage.")
    parser.add_argument("--backend", default=os.getenv("STORAGE_BACKEND", "local"))
    parser.add_argument("--uri", default=os.getenv("STORAGE_URI", "./data/bronze"))
    parser.add_argument("--cold-root", default=None, help="default: sibling 'cold' of --uri")
    parser.add_argument("--hot-hours", type=int, default=24)
    parser.add_argument("--codec", choices=sorted(DEFAULT_LEVEL), default=DEFAULT_CODEC)
    parser.add_argument("--level", type=int, default=None)
    args = parser.parse_args()

    filesystem, hot_root = resolve(args.backend, args.uri)
    cold_root = args.cold_root or default_cold_root(hot_root)
    report = archive(
        filesystem,
        hot_root,
        cold_root,
        now=datetime.now(UTC),
        hot_window=timedelta(hours=args.hot_hours),
        codec=args.codec,
        level=args.level,
    )
    ratio = report.cold_bytes / report.hot_bytes if report.hot_bytes else 0
    print(
        f"{len(report.partitions)} partitions, {report.rows} rows archived to {cold_root} "
        f"({report.hot_bytes} -> {report.cold_bytes} bytes, ratio {ratio:.2f})"
    )


if __name__ == "__main__":
    main()
