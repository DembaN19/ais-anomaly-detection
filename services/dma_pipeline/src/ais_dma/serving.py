"""Compact per-vessel daily aggregates in Postgres (schema ``ml``), for the API and dbt."""

from __future__ import annotations

from datetime import date

import pyarrow as pa
import sqlalchemy as sa

_CHUNK = 5000


def build_table(metadata: sa.MetaData) -> sa.Table:
    """Declare ``gold_vessel_day`` (one row per vessel and day) in the given metadata."""
    return sa.Table(
        "gold_vessel_day",
        metadata,
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("mmsi", sa.BigInteger, primary_key=True),
        sa.Column("n_obs", sa.BigInteger, nullable=False),
        sa.Column("first_ts", sa.DateTime(timezone=True)),
        sa.Column("last_ts", sa.DateTime(timezone=True)),
        sa.Column("n_gaps", sa.BigInteger),
        sa.Column("max_gap_s", sa.Float),
        sa.Column("n_jumps", sa.BigInteger),
        sa.Column("max_calculated_speed_kn", sa.Float),
        sa.Column("mean_sog_kn", sa.Float),
        sa.Column("max_course_change_deg", sa.Float),
        sa.Column("max_quality_flags", sa.Integer),
        sa.Column("feature_version", sa.String(16)),
    )


def replace_day(engine: sa.Engine, day: date, aggregates: pa.Table) -> int:
    """Replace the aggregates of a day in one transaction (re-running a day never duplicates).

    Args:
        engine: Synchronous engine of the target database.
        day: Archive day.
        aggregates: Output of ``gold.vessel_day``.

    Returns:
        The number of rows stored for the day.
    """
    schema = "ml" if engine.dialect.name == "postgresql" else None
    metadata = sa.MetaData(schema=schema)
    table = build_table(metadata)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
        conn.execute(sa.delete(table).where(table.c.day == day))
        rows = [{"day": day, **row} for row in aggregates.to_pylist()]
        for start in range(0, len(rows), _CHUNK):
            conn.execute(sa.insert(table), rows[start : start + _CHUNK])
    return len(rows)
