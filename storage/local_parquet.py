from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pyarrow.parquet as pq

from libs.ais_common.schemas import AISPosition
from storage.arrow_table import partition_by_hour, to_arrow_table


class LocalParquetStore:
    def __init__(self, base_path: str):
        self.base = Path(base_path)
        self.base.mkdir(parents=True, exist_ok=True)

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        """Write the batch as one Parquet file per observation-hour partition.

        Args:
            events: The positions to persist.
        """
        for partition, rows in partition_by_hour(events).items():
            directory = self.base / partition
            directory.mkdir(parents=True, exist_ok=True)
            # Named after the first event of the partition: a replayed batch overwrites
            # its own file instead of duplicating rows.
            final = directory / f"part-{rows[0].event_id}.parquet"
            # Write then rename, so readers never see a truncated file after a crash.
            tmp = final.with_suffix(".parquet.tmp")
            pq.write_table(to_arrow_table(rows), tmp, compression="zstd")
            tmp.replace(final)
