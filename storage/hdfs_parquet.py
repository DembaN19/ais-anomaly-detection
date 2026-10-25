from __future__ import annotations

from collections.abc import Sequence
import os
import uuid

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
        path = f"{self.base_path}/year={event.observed_at:%Y}/month={event.observed_at:%m}/day={event.observed_at:%d}/hour={event.observed_at:%H}/part-{uuid.uuid4()}.parquet"
        table = pa.Table.from_pylist([e.model_dump(mode="python") for e in events])
        with self.fs.open_output_stream(path) as sink:
            pq.write_table(table, sink, compression="zstd")
