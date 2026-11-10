from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC
from typing import Any

import pyarrow as pa

from libs.ais_common.schemas import AISPosition

_TIMESTAMP = pa.timestamp("us", tz="UTC")

# Explicit schema: inference fails on uuid.UUID and types all-null columns as `null`,
# which makes files of the same partition incompatible for downstream readers.
AIS_POSITION_SCHEMA = pa.schema(
    [
        ("schema_version", pa.string()),
        ("event_id", pa.string()),
        ("source", pa.string()),
        ("observed_at", _TIMESTAMP),
        ("ingested_at", _TIMESTAMP),
        ("mmsi", pa.int64()),
        ("imo", pa.int64()),
        ("vessel_name", pa.string()),
        ("latitude", pa.float64()),
        ("longitude", pa.float64()),
        ("sog_knots", pa.float64()),
        ("cog_deg", pa.float64()),
        ("heading_deg", pa.int32()),
        ("vessel_type", pa.int32()),
        ("destination", pa.string()),
        ("eta", _TIMESTAMP),
        ("navigational_status", pa.int32()),
        ("draught_m", pa.float64()),
    ]
)


def _to_row(event: AISPosition) -> dict[str, Any]:
    """Dump an event to a dict whose values Arrow can convert.

    Args:
        event: The AIS position to dump.

    Returns:
        The row, with the event_id as a string.
    """
    row = event.model_dump(mode="python")
    row["event_id"] = str(event.event_id)
    return row


def to_arrow_table(events: Sequence[AISPosition]) -> pa.Table:
    """Convert AIS positions to an Arrow table with the bronze schema.

    Args:
        events: The positions to convert.

    Returns:
        The table, typed with AIS_POSITION_SCHEMA.
    """
    return pa.Table.from_pylist([_to_row(e) for e in events], schema=AIS_POSITION_SCHEMA)


def partition_by_hour(events: Sequence[AISPosition]) -> dict[str, list[AISPosition]]:
    """Group events by their Hive-style observation-hour partition.

    Args:
        events: The positions to group.

    Returns:
        A mapping from "year=YYYY/month=MM/day=DD/hour=HH" to its events.
    """
    by_hour: dict[str, list[AISPosition]] = {}
    for event in events:
        key = event.observed_at.astimezone(UTC).strftime("year=%Y/month=%m/day=%d/hour=%H")
        by_hour.setdefault(key, []).append(event)
    return by_hour
