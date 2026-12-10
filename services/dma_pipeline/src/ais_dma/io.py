"""Object-store helpers: same filesystems as ``storage.cold_tier``, atomic writes."""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pyarrow import fs

_CHUNK = 8 * 1024 * 1024


def open_store(backend: str, uri: str) -> tuple[fs.FileSystem, str]:
    """Map the storage settings to a filesystem and a root path.

    Args:
        backend: "local", "s3" or "minio".
        uri: Local directory, or "s3://bucket[/prefix]".

    Returns:
        The filesystem and the root, as a path of that filesystem.

    Raises:
        ValueError: For an unsupported backend.
    """
    backend = backend.lower()
    if backend == "local":
        return fs.LocalFileSystem(), Path(uri).resolve().as_posix()
    if backend in {"s3", "minio"}:
        from storage.s3_parquet import s3_connection_options

        options = s3_connection_options(os.getenv("S3_ENDPOINT_URL"))
        return fs.S3FileSystem(**options), uri.removeprefix("s3://").rstrip("/")
    raise ValueError(f"Unsupported DMA_STORAGE_BACKEND={backend!r}")


def exists(filesystem: fs.FileSystem, path: str) -> bool:
    """Tell whether a file exists."""
    return filesystem.get_file_info(path).type == fs.FileType.File


def _is_local(filesystem: fs.FileSystem) -> bool:
    return isinstance(filesystem, fs.LocalFileSystem)


def write_parquet(filesystem: fs.FileSystem, path: str, table: pa.Table) -> int:
    """Write a table as one Parquet file, replacing any previous version of the partition.

    Local filesystems write then rename so a crash never leaves a truncated file; object
    stores commit the object when the stream closes.

    Args:
        filesystem: Target filesystem.
        path: Final path of the file.
        table: Rows to write.

    Returns:
        The size of the written file in bytes.
    """
    return write_parquet_parts(filesystem, path, table.schema, [table])


def write_parquet_parts(
    filesystem: fs.FileSystem, path: str, schema: pa.Schema, parts: Iterable[pa.Table]
) -> int:
    """Write tables one after the other into one Parquet file, as ``write_parquet`` does.

    Each part is written as soon as it comes, so only one is in memory at a time.

    Args:
        filesystem: Target filesystem.
        path: Final path of the file.
        schema: Schema of every part (and of the file when there is none).
        parts: Rows to write, in file order.

    Returns:
        The size of the written file in bytes.
    """
    if _is_local(filesystem):
        filesystem.create_dir(path.rsplit("/", 1)[0], recursive=True)
    target = f"{path}.tmp" if _is_local(filesystem) else path
    with (
        filesystem.open_output_stream(target) as sink,
        pq.ParquetWriter(sink, schema, compression="zstd", compression_level=6) as writer,
    ):
        for part in parts:
            writer.write_table(part, row_group_size=1_000_000)
    if _is_local(filesystem):
        filesystem.move(target, path)
    return filesystem.get_file_info(path).size


def read_parquet(
    filesystem: fs.FileSystem, path: str, columns: list[str] | None = None
) -> pa.Table:
    """Read a Parquet file (all columns, or a subset)."""
    with filesystem.open_input_file(path) as source:
        return pq.read_table(source, columns=columns)


def put_file(filesystem: fs.FileSystem, local_path: str, path: str) -> int:
    """Upload a local file and check the stored size.

    Args:
        filesystem: Target filesystem.
        local_path: File to upload.
        path: Destination path.

    Returns:
        The stored size in bytes.

    Raises:
        OSError: If the stored size differs from the local size (the object is deleted).
    """
    if _is_local(filesystem):
        filesystem.create_dir(path.rsplit("/", 1)[0], recursive=True)
    target = f"{path}.tmp" if _is_local(filesystem) else path
    with open(local_path, "rb") as source, filesystem.open_output_stream(target) as sink:
        shutil.copyfileobj(source, sink, _CHUNK)
    if _is_local(filesystem):
        filesystem.move(target, path)
    stored = filesystem.get_file_info(path).size
    expected = os.path.getsize(local_path)
    if stored != expected:
        filesystem.delete_file(path)
        raise OSError(f"{path}: {stored} bytes stored, {expected} expected")
    return stored
