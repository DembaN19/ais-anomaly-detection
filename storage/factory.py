from __future__ import annotations

from storage.hdfs_parquet import HDFSParquetStore
from storage.local_parquet import LocalParquetStore
from storage.s3_parquet import S3ParquetStore


def build_store(backend: str, uri: str):
    backend = backend.lower()
    if backend == "local":
        return LocalParquetStore(uri)
    if backend in {"s3", "minio"}:
        value = uri.removeprefix("s3://")
        bucket, _, prefix = value.partition("/")
        return S3ParquetStore(bucket=bucket, prefix=prefix or "bronze")
    if backend == "hdfs":
        return HDFSParquetStore(uri)
    raise ValueError(f"Unsupported STORAGE_BACKEND={backend!r}")
