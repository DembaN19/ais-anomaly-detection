from __future__ import annotations

import os
from collections.abc import Sequence

import pyarrow as pa
import pyarrow.parquet as pq
from pyarrow import fs

from libs.ais_common.schemas import AISPosition
from storage.local_parquet import LocalParquetStore


class S3ParquetStore:
    """S3-compatible store. Requires AWS credentials or an instance/role configuration."""

    def __init__(self, bucket: str, prefix: str = "bronze"):
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        endpoint = os.getenv("S3_ENDPOINT_URL")
        kwargs = {}
        if endpoint and "localhost" in endpoint:
            kwargs["endpoint_override"] = endpoint
        self.fs = fs.S3FileSystem(**kwargs)

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        if not events:
            return
        event = events[0]
        dt = event.observed_at
        path = f"{self.bucket}/{self.prefix}/year={dt:%Y}/month={dt:%m}/day={dt:%d}/hour={dt:%H}/part-{event.event_id}.parquet"
        table = pa.Table.from_pylist([e.model_dump(mode="python") for e in events])
        with self.fs.open_output_stream(path) as sink:
            pq.write_table(table, sink, compression="zstd")
