from __future__ import annotations

import os
import uuid
from collections.abc import Sequence

import pyarrow as pa
import pyarrow.parquet as pq
from pyarrow import fs

from libs.ais_common.schemas import AISPosition


class HDFSParquetStore:
    def __init__(self, base_path: str):
        host = os.getenv("HDFS_HOST", "localhost")
        port = int(os.getenv("HDFS_PORT", "8020"))
        user = os.getenv("HDFS_USER") or None
        self.base_path = base_path.rstrip("/")
        self.fs = fs.HadoopFileSystem(host=host, port=port, user=user)

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        if not events:
            return
        event = events[0]
        dt = event.observed_at
        path = (
            f"{self.base_path}/year={dt:%Y}/month={dt:%m}/day={dt:%d}/hour={dt:%H}"
            f"/part-{uuid.uuid4()}.parquet"
        )
        table = pa.Table.from_pylist([e.model_dump(mode="python") for e in events])
        with self.fs.open_output_stream(path) as sink:
            pq.write_table(table, sink, compression="zstd")
