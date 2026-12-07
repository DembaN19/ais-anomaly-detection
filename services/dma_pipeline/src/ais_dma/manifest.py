"""Ingestion manifest: one row per archive day, the source of truth for resume and hand-over."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa

LAYERS = ("bronze", "silver", "gold", "events", "weather", "features", "score", "load")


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
            sa.Column("etag", sa.Text),
            sa.Column("crc64nvme", sa.String(32)),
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
            sa.Column("rows_weather_missing", sa.BigInteger),
            sa.Column("rows_vessel_hours", sa.BigInteger),
            sa.Column("rows_alerts", sa.BigInteger),
            sa.Column("model_versions", sa.Text),
            sa.Column("detail_status", sa.String(8), nullable=False, server_default="kept"),
            sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text),
            sa.Column("code_version", sa.String(40)),
            sa.Column("updated_at", sa.DateTime(timezone=True)),
        )

    def ensure(self) -> None:
        """Create the schema and the table when missing, and add the columns of newer layers.

        A manifest created by an older version keeps its rows: missing columns are added
        with their default (``pending`` for a layer status), so the new layers run on the
        days already done without downloading them again.
        """
        with self.engine.begin() as conn:
            if self.schema:
                conn.execute(sa.text(f"create schema if not exists {self.schema}"))
            self.metadata.create_all(conn)
            present = {
                column["name"]
                for column in sa.inspect(conn).get_columns(self.table.name, schema=self.schema)
            }
            for column in self.table.columns:
                if column.name not in present:
                    conn.execute(sa.text(self._add_column_sql(column)))

    def _add_column_sql(self, column: sa.Column) -> str:
        """``ALTER TABLE ... ADD COLUMN`` statement for a column missing from the table."""
        name = f"{self.schema}.{self.table.name}" if self.schema else self.table.name
        ddl = f"alter table {name} add column {column.name} "
        ddl += column.type.compile(dialect=self.engine.dialect)
        if column.server_default is not None:
            ddl += f" not null default '{column.server_default.arg}'"
        return ddl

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

    def days_with_status(self, layer: str, status: str, start: date, end: date) -> list[date]:
        """Days of [start, end] whose ``layer`` has ``status``, oldest first."""
        column = self.table.c[f"{layer}_status"]
        query = (
            sa.select(self.table.c.day)
            .where(column == status, self.table.c.day >= start, self.table.c.day <= end)
            .order_by(self.table.c.day)
        )
        with self.engine.connect() as conn:
            return [row[0] for row in conn.execute(query)]

    def last_day_with(self, layer: str, status: str) -> date | None:
        """Most recent day whose ``layer`` has ``status``, or None."""
        column = self.table.c[f"{layer}_status"]
        query = sa.select(sa.func.max(self.table.c.day)).where(column == status)
        with self.engine.connect() as conn:
            return conn.execute(query).scalar()

    def summary(self, start: date, end: date) -> list[dict[str, Any]]:
        """Rows of the manifest between two days, oldest first."""
        query = (
            sa.select(self.table)
            .where(self.table.c.day >= start, self.table.c.day <= end)
            .order_by(self.table.c.day)
        )
        with self.engine.connect() as conn:
            return [dict(row) for row in conn.execute(query).mappings()]
