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


def _sa_type(arrow_type: pa.DataType) -> sa.types.TypeEngine:
    if pa.types.is_boolean(arrow_type):
        return sa.Boolean()
    if pa.types.is_integer(arrow_type):
        return sa.BigInteger()
    if pa.types.is_floating(arrow_type):
        return sa.Float()
    if pa.types.is_timestamp(arrow_type):
        return sa.DateTime(timezone=True)
    if pa.types.is_date(arrow_type):
        return sa.Date()
    return sa.Text()


def replace_day_table(engine: sa.Engine, name: str, day: date, table: pa.Table) -> int:
    """Replace the rows of a day in a per-day events table (created from the Arrow schema).

    The table gets a ``day`` column; ``(day, event_id)`` is its primary key, so a day replayed
    never duplicates an event.

    Args:
        engine: Synchronous engine of the target database.
        name: Table name in schema ``ml`` (e.g. ``dark_events``).
        day: Archive day.
        table: Events with an ``event_id`` column.

    Returns:
        The number of rows stored for the day.
    """
    schema = "ml" if engine.dialect.name == "postgresql" else None
    metadata = sa.MetaData(schema=schema)
    columns = [sa.Column("day", sa.Date, primary_key=True)]
    for field in table.schema:
        columns.append(
            sa.Column(field.name, _sa_type(field.type), primary_key=field.name == "event_id")
        )
    target = sa.Table(name, metadata, *columns)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
        conn.execute(sa.delete(target).where(target.c.day == day))
        rows = [{"day": day, **row} for row in table.to_pylist()]
        for start in range(0, len(rows), _CHUNK):
            conn.execute(sa.insert(target), rows[start : start + _CHUNK])
    return len(rows)
