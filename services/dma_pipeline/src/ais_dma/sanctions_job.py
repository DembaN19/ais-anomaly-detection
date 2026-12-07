"""Referential snapshots and sanctions matching, run apart from the per-day AIS layers.

The lists change independently of the AIS archives: they are snapshotted once a day and the
whole fleet seen so far (the identity state of the last processed day) is matched against the
latest snapshot. The matches table is replaced as a whole; the human reviews are kept apart,
append-only, and keyed by a stable ``match_id``, so a new snapshot never erases a decision.
"""

from __future__ import annotations

import logging
from dataclasses import asdict

from services.dma_pipeline.src.ais_dma import referentials, sanctions, serving, source
from services.dma_pipeline.src.ais_dma.io import exists, read_parquet, write_parquet
from services.dma_pipeline.src.ais_dma.layout import identity_state_key, sanctions_matches_key
from services.dma_pipeline.src.ais_dma.pipeline import Context

logger = logging.getLogger(__name__)


def refresh_referentials(ctx: Context) -> list[referentials.Snapshot]:
    """Snapshot every configured list, store its entries and register it in Postgres.

    Args:
        ctx: Run context.

    Returns:
        The snapshots taken.
    """
    client = ctx.http or source.make_client()
    snapshots, entries = referentials.refresh(
        client, ctx.filesystem, ctx.root, list(ctx.settings.referential_sources)
    )
    if ctx.engine is not None:
        for snapshot in snapshots:
            count = sum(1 for name in entries["source"].to_pylist() if name == snapshot.source)
            serving.record_snapshot(ctx.engine, asdict(snapshot), count)
    return snapshots


def match_latest(ctx: Context) -> int | None:
    """Match the latest identity state against the latest referential entries.

    Args:
        ctx: Run context.

    Returns:
        The number of matches, or None when there is nothing to match yet (no snapshot, or
        no AIS day processed).
    """
    entries_day = referentials.latest_entries_day(ctx.filesystem, ctx.root)
    identity_day = ctx.manifest.last_day_with("events", "ok")
    if entries_day is None or identity_day is None:
        logger.warning("nothing to match: entries %s, identity %s", entries_day, identity_day)
        return None
    state_key = identity_state_key(ctx.root, identity_day)
    if not exists(ctx.filesystem, state_key):
        logger.warning("identity state of %s is missing", identity_day)
        return None
    vessels = read_parquet(ctx.filesystem, state_key)
    entries = read_parquet(ctx.filesystem, referentials.entries_key(ctx.root, entries_day))
    matches = sanctions.match(vessels, entries)
    write_parquet(ctx.filesystem, sanctions_matches_key(ctx.root, identity_day), matches)
    if ctx.engine is not None:
        serving.ensure_review_tables(ctx.engine)
        serving.replace_table(ctx.engine, "sanctions_matches", matches, key="match_id")
        serving.create_reviewed_view(ctx.engine)
    logger.info("%s matches (identity %s, entries %s)", matches.num_rows, identity_day, entries_day)
    return matches.num_rows
