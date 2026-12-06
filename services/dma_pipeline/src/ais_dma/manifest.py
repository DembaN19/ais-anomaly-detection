"""Ingestion manifest: one row per archive day, the source of truth for resume and hand-over."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa

LAYERS = ("bronze", "silver", "gold", "events", "load")


def to_sync_url(url: str) -> str:
    """Turn an asyncpg SQLAlchemy URL into a synchronous psycopg2 one (Airflow side)."""
    return url.replace("+asyncpg", "+psycopg2")


class Manifest:
    """Per-day status of each layer, stored in Postgres (schema ``ml``) or SQLite in tests."""

    def __init__(self, engine: sa.Engine):
        self.engine = engine
        self.schema = "ml" if engine.dialect.name == "postgresql" else None
        self.metadata = sa.MetaData(schema=self.schema)
        self.table = sa.Table(
            "dma_ingestion_manifest",
            self.metadata,
            sa.Column("day", sa.Date, primary_key=True),
            sa.Column("url", sa.Text),
            sa.Column("sha256", sa.String(64)),
            sa.Column("size_bytes", sa.BigInteger),
            *(
                sa.Column(
                    f"{layer}_status", sa.String(16), nullable=False, server_default="pending"
                )
                for layer in LAYERS
            ),
            sa.Column("rows_read", sa.BigInteger),
            sa.Column("rows_malformed", sa.BigInteger),
            sa.Column("rows_duplicate", sa.BigInteger),
            sa.Column("rows_quarantined", sa.BigInteger),
            sa.Column("rows_silver", sa.BigInteger),
            sa.Column("rows_gold", sa.BigInteger),
            sa.Column("rows_events", sa.BigInteger),
            sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text),
            sa.Column("code_version", sa.String(40)),
            sa.Column("updated_at", sa.DateTime(timezone=True)),
        )

    def ensure(self) -> None:
        """Create the schema and the table when missing."""
        with self.engine.begin() as conn:
            if self.schema:
                conn.execute(sa.text(f"create schema if not exists {self.schema}"))
            self.metadata.create_all(conn)

    def get(self, day: date) -> dict[str, Any] | None:
        """Return the row of a day, or None."""
        with self.engine.connect() as conn:
            row = conn.execute(sa.select(self.table).where(self.table.c.day == day)).mappings()
            found = row.first()
        return dict(found) if found else None

    def mark(self, day: date, *, failed: bool = False, **fields: Any) -> None:
        """Insert or update the row of a day.

        Args:
            day: Archive day.
            failed: Count one more failed attempt.
            **fields: Columns to set (``silver_status="ok"``, ``rows_gold=12``...).
        """
        values = {**fields, "updated_at": datetime.now(UTC)}
        with self.engine.begin() as conn:
            current = conn.execute(
                sa.select(self.table.c.attempts).where(self.table.c.day == day)
            ).first()
            if current is None:
                values["attempts"] = 1 if failed else 0
                conn.execute(sa.insert(self.table).values(day=day, **values))
                return
            if failed:
                values["attempts"] = current[0] + 1
            conn.execute(sa.update(self.table).where(self.table.c.day == day).values(**values))

    def first_gap(self, start: date, end: date) -> date | None:
        """First day of [start, end] whose Gold and load layers are not both ok.

        Args:
            start: First day of the history.
            end: Last day that must be complete (inclusive).

        Returns:
            The first incomplete day, or None when the history is contiguous.
        """
        if end < start:
            return None
        done = sa.select(self.table.c.day).where(
            self.table.c.gold_status == "ok",
            self.table.c.load_status == "ok",
            self.table.c.day >= start,
            self.table.c.day <= end,
        )
        with self.engine.connect() as conn:
            complete = {row[0] for row in conn.execute(done)}
        day = start
        while day <= end:
            if day not in complete:
                return day
            day += timedelta(days=1)
        return None

    def summary(self, start: date, end: date) -> list[dict[str, Any]]:
        """Rows of the manifest between two days, oldest first."""
        query = (
            sa.select(self.table)
            .where(self.table.c.day >= start, self.table.c.day <= end)
            .order_by(self.table.c.day)
        )
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]
