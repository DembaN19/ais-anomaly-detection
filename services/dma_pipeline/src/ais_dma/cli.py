"""Command line used by the Airflow DAGs: python -m services.dma_pipeline.src.ais_dma.cli ..."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, date, datetime, timedelta

import sqlalchemy as sa

from services.dma_pipeline.src.ais_dma import pipeline, source
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import open_store
from services.dma_pipeline.src.ais_dma.manifest import Manifest, to_sync_url


def _yesterday() -> date:
    return datetime.now(UTC).date() - timedelta(days=1)


def _day(value: str) -> date:
    return date.fromisoformat(value)


def build_context(settings: DmaSettings) -> pipeline.Context:
    """Open the store, the database and the manifest from the settings."""
    filesystem, root = open_store(settings.backend, settings.storage_uri)
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set")
    engine = sa.create_engine(to_sync_url(settings.database_url), pool_pre_ping=True)
    manifest = Manifest(engine)
    manifest.ensure()
    return pipeline.Context(settings, filesystem, root, manifest, engine)


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    parser = argparse.ArgumentParser(description="DMA Gold ML pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify-source", help="HEAD one archive (no download)")
    verify.add_argument("--day", type=_day, required=True)
    one = sub.add_parser("process-day", help="run the missing layers of one day")
    one.add_argument("--day", type=_day, required=True)
    one.add_argument("--force", action="store_true")
    back = sub.add_parser("backfill", help="process the whole history, resuming")
    back.add_argument("--start", type=_day, default=None)
    back.add_argument("--end", type=_day, default=None, help="default: yesterday")
    back.add_argument("--force", action="store_true")
    back.add_argument("--continue-on-error", action="store_true")
    day_cmd = sub.add_parser("daily", help="process yesterday if the history is contiguous")
    day_cmd.add_argument("--date", type=_day, default=None, help="default: yesterday")
    status = sub.add_parser("status", help="manifest summary")
    status.add_argument("--start", type=_day, default=None)
    status.add_argument("--end", type=_day, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = DmaSettings.from_env()

    if args.command == "verify-source":
        info = source.head(source.make_client(), source.archive_url(settings, args.day))
        print(json.dumps(info, indent=2))
        return 0 if info["status"] == 200 else 1

    ctx = build_context(settings)
    if args.command == "process-day":
        print(pipeline.process_day(ctx, args.day, force=args.force))
        return 0
    if args.command == "backfill":
        start = args.start or settings.start_date
        result = pipeline.backfill(
            ctx,
            start,
            args.end or _yesterday(),
            force=args.force,
            continue_on_error=args.continue_on_error,
        )
        print({key: len(days) for key, days in result.items()})
        return 1 if result["failed"] else 0
    if args.command == "daily":
        print(pipeline.daily(ctx, args.date or _yesterday()))
        return 0
    start, end = args.start or settings.start_date, args.end or _yesterday()
    for row in ctx.manifest.summary(start, end):
        print(
            row["day"], row["bronze_status"], row["silver_status"], row["gold_status"],
            row["load_status"], row["rows_gold"], row["last_error"] or "",
        )  # fmt: skip
    gap = ctx.manifest.first_gap(start, end)
    print(f"first incomplete day: {gap}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
