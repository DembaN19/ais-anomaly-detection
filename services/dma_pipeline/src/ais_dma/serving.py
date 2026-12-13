"""Compact per-vessel daily aggregates in Postgres (schema ``ml``), for the API and dbt."""

from __future__ import annotations

from datetime import UTC, date, datetime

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


def _add_missing_columns(conn: sa.Connection, table: sa.Table) -> None:
    """Add (nullable) the columns a newer detector version introduced to an existing table."""
    present = {c["name"] for c in sa.inspect(conn).get_columns(table.name, schema=table.schema)}
    qualified = f"{table.schema}.{table.name}" if table.schema else table.name
    for column in table.columns:
        if column.name not in present:
            sql_type = column.type.compile(dialect=conn.dialect)
            conn.execute(sa.text(f"alter table {qualified} add column {column.name} {sql_type}"))


def replace_day_table(
    engine: sa.Engine, name: str, day: date, table: pa.Table, key: str = "event_id"
) -> int:
    """Replace the rows of a day in a per-day events table (created from the Arrow schema).

    The table gets a ``day`` column; ``(day, event_id)`` is its primary key, so a day replayed
    never duplicates an event.

    Args:
        engine: Synchronous engine of the target database.
        name: Table name in schema ``ml`` (e.g. ``dark_events``).
        day: Archive day.
        table: Rows of the day.
        key: Column that, with ``day``, is the primary key.

    Returns:
        The number of rows stored for the day.
    """
    schema = "ml" if engine.dialect.name == "postgresql" else None
    metadata = sa.MetaData(schema=schema)
    columns = [sa.Column("day", sa.Date, primary_key=True)]
    for field in table.schema:
        columns.append(sa.Column(field.name, _sa_type(field.type), primary_key=field.name == key))
    target = sa.Table(name, metadata, *columns)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
        _add_missing_columns(conn, target)
        conn.execute(sa.delete(target).where(target.c.day == day))
        rows = [{"day": day, **row} for row in table.to_pylist()]
        for start in range(0, len(rows), _CHUNK):
            conn.execute(sa.insert(target), rows[start : start + _CHUNK])
    return len(rows)


def _schema_of(engine: sa.Engine) -> str | None:
    return "ml" if engine.dialect.name == "postgresql" else None


def replace_table(engine: sa.Engine, name: str, table: pa.Table, key: str) -> int:
    """Replace the whole content of a table (created from the Arrow schema) in one transaction.

    Args:
        engine: Synchronous engine of the target database.
        name: Table name in schema ``ml``.
        table: New content.
        key: Primary key column.

    Returns:
        The number of rows stored.
    """
    schema = _schema_of(engine)
    metadata = sa.MetaData(schema=schema)
    columns = [
        sa.Column(field.name, _sa_type(field.type), primary_key=field.name == key)
        for field in table.schema
    ]
    target = sa.Table(name, metadata, *columns)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
        _add_missing_columns(conn, target)  # a newer profile version adds columns
        conn.execute(sa.delete(target))
        rows = table.to_pylist()
        for start in range(0, len(rows), _CHUNK):
            conn.execute(sa.insert(target), rows[start : start + _CHUNK])
    return len(rows)


REVIEW_STATUSES = ("confirmed", "rejected", "needs_information", "pending")


def _review_tables(metadata: sa.MetaData) -> tuple[sa.Table, sa.Table]:
    """Declare the snapshot register and the append-only review history."""
    snapshots = sa.Table(
        "referential_snapshots",
        metadata,
        sa.Column("snapshot_id", sa.String(80), primary_key=True),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("authority", sa.Text, nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report_date", sa.Date),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("n_entries", sa.BigInteger),
        sa.Column("parser_version", sa.String(16)),
    )
    reviews = sa.Table(
        "match_reviews",
        metadata,
        sa.Column("review_id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("match_id", sa.String(40), nullable=False, index=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("reviewer", sa.Text, nullable=False),
        sa.Column("comment", sa.Text),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    return snapshots, reviews


def ensure_review_tables(engine: sa.Engine) -> tuple[sa.Table, sa.Table]:
    """Create the snapshot register and the review history (and, on Postgres, the view
    ``ml.sanctions_matches_reviewed``: every match with its latest review, ``pending`` if none).

    Returns:
        The two tables.
    """
    schema = _schema_of(engine)
    metadata = sa.MetaData(schema=schema)
    snapshots, reviews = _review_tables(metadata)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
    return snapshots, reviews


_REVIEWED_VIEW = """
create or replace view ml.sanctions_matches_reviewed as
select m.*, coalesce(r.status, 'pending') as review_status, r.reviewer,
       r.comment as review_comment, r.decided_at as reviewed_at
from ml.sanctions_matches m
left join lateral (
    select status, reviewer, comment, decided_at from ml.match_reviews
    where match_reviews.match_id = m.match_id order by decided_at desc, review_id desc limit 1
) r on true
"""


def create_reviewed_view(engine: sa.Engine) -> None:
    """(Re)create the view of matches with their latest review (Postgres only)."""
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(sa.text(_REVIEWED_VIEW))


def record_snapshot(engine: sa.Engine, snapshot: dict, n_entries: int) -> None:
    """Register a snapshot (idempotent: the same snapshot id is stored once)."""
    snapshots, _ = ensure_review_tables(engine)
    values = {k: snapshot[k] for k in snapshots.c.keys() if k in snapshot}
    values["retrieved_at"] = datetime.fromisoformat(snapshot["retrieved_at"])
    values["report_date"] = (
        date.fromisoformat(snapshot["report_date"]) if snapshot.get("report_date") else None
    )
    values["n_entries"] = n_entries
    with engine.begin() as conn:
        conn.execute(sa.delete(snapshots).where(snapshots.c.snapshot_id == values["snapshot_id"]))
        conn.execute(sa.insert(snapshots).values(**values))


def record_review(
    engine: sa.Engine, match_id: str, status: str, reviewer: str, comment: str | None
) -> None:
    """Append a human decision on a match (history is never overwritten).

    Raises:
        ValueError: For an unknown status.
    """
    if status not in REVIEW_STATUSES:
        raise ValueError(f"status must be one of {REVIEW_STATUSES}")
    _, reviews = ensure_review_tables(engine)
    with engine.begin() as conn:
        conn.execute(
            sa.insert(reviews).values(
                match_id=match_id,
                status=status,
                reviewer=reviewer,
                comment=comment,
                decided_at=datetime.now(UTC),
            )
        )


def replace_days(engine: sa.Engine, name: str, table: pa.Table, start: date, end: date) -> int:
    """Replace the rows of [start, end] of a table keyed by ``day`` (history outside is kept)."""
    schema = _schema_of(engine)
    metadata = sa.MetaData(schema=schema)
    columns = [
        sa.Column(field.name, _sa_type(field.type), primary_key=field.name == "day")
        for field in table.schema
    ]
    target = sa.Table(name, metadata, *columns)
    with engine.begin() as conn:
        if schema:
            conn.execute(sa.text(f"create schema if not exists {schema}"))
        metadata.create_all(conn)
        _add_missing_columns(conn, target)
        conn.execute(sa.delete(target).where(target.c.day >= start, target.c.day <= end))
        rows = table.to_pylist()
        if rows:
            conn.execute(sa.insert(target), rows)
    return len(rows)
