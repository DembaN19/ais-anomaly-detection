from __future__ import annotations

from collections.abc import Sequence
from datetime import timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from libs.ais_common.schemas import AISPosition


class LocalParquetStore:
    def __init__(self, base_path: str):
        self.base = Path(base_path)
        self.base.mkdir(parents=True, exist_ok=True)

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        if not events:
            return
        by_hour: dict[str, list[AISPosition]] = {}
        for event in events:
            dt = event.observed_at.astimezone(timezone.utc)
            key = dt.strftime("year=%Y/month=%m/day=%d/hour=%H")
            by_hour.setdefault(key, []).append(event)

        for partition, rows in by_hour.items():
            directory = self.base / partition
            directory.mkdir(parents=True, exist_ok=True)
            filename = directory / f"part-{events[0].event_id}.parquet"
            table = pa.Table.from_pylist([e.model_dump(mode="python") for e in rows])
            pq.write_table(table, filename, compression="zstd")
