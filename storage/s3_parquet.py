from __future__ import annotations

import os
from collections.abc import Sequence
from urllib.parse import urlsplit

import pyarrow.parquet as pq
from pyarrow import fs

from libs.ais_common.schemas import AISPosition
from storage.arrow_table import partition_by_hour, to_arrow_table


def s3_connection_options(endpoint: str | None) -> dict[str, str]:
    """Translate S3_ENDPOINT_URL into pyarrow S3FileSystem options.

    Args:
        endpoint: An S3-compatible endpoint such as "http://minio:9000"; empty means AWS.

    Returns:
        The endpoint_override and scheme options, or nothing to target AWS.
    """
    if not endpoint:
        return {}
    url = urlsplit(endpoint)
    return {"endpoint_override": url.netloc, "scheme": url.scheme or "https"}


class S3ParquetStore:
    """S3-compatible store (AWS, MinIO).

    Credentials and region come from the standard AWS environment variables
    (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION) or an instance role.
    """

    def __init__(
        self, bucket: str, prefix: str = "bronze", filesystem: fs.FileSystem | None = None
    ):
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.fs = filesystem or fs.S3FileSystem(
            **s3_connection_options(os.getenv("S3_ENDPOINT_URL"))
        )

    async def append_batch(self, events: Sequence[AISPosition]) -> None:
        """Write the batch as one Parquet object per observation-hour partition.

        Args:
            events: The positions to persist.
        """
        for partition, rows in partition_by_hour(events).items():
            # Named after the first event of the partition: a replayed batch overwrites
            # its own object instead of duplicating rows. S3 PUTs are atomic.
            path = f"{self.bucket}/{self.prefix}/{partition}/part-{rows[0].event_id}.parquet"
            with self.fs.open_output_stream(path) as sink:
                pq.write_table(to_arrow_table(rows), sink, compression="zstd")
