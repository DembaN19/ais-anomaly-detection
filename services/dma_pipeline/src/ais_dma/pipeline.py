"""One archive day through bronze -> silver -> gold -> events -> load, and the two run modes.

``backfill`` walks the whole history; ``daily`` processes yesterday after checking that the
history is contiguous. Both call ``process_day``, so the daily run enriches the Gold ML table
exactly as the backfill did. Every layer is idempotent (a partition is replaced as a whole) and
the manifest records what is done, so an interrupted run resumes where it stopped.
"""

from __future__ import annotations

import logging
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import httpx
import pyarrow as pa
import sqlalchemy as sa
from pyarrow import fs

from services.dma_pipeline.src.ais_dma import events, gold, serving, silver, source
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import exists, read_parquet, write_parquet
from services.dma_pipeline.src.ais_dma.layout import (
    bronze_key,
    events_key,
    gold_key,
    gold_state_key,
    gold_vessel_day_key,
    identity_state_key,
    silver_key,
)
from services.dma_pipeline.src.ais_dma.manifest import Manifest

CODE_VERSION = "dma-2"
logger = logging.getLogger(__name__)


class MissingPredecessorError(RuntimeError):
    """A layer of a day needs the state left by the previous day, which is not there."""


class ContinuityError(RuntimeError):
    """The history has a hole: the daily run refuses to continue past it."""


@dataclass
class Context:
    """Everything one run needs."""

    settings: DmaSettings
    filesystem: fs.FileSystem
    root: str
    manifest: Manifest
    engine: sa.Engine | None = None
    http: httpx.Client | None = None


def _bronze(ctx: Context, day: date) -> dict[str, Any]:
    client = ctx.http or source.make_client()
    url = source.archive_url(ctx.settings, day)
    sha, size = source.fetch_archive(
        client, url, ctx.filesystem, bronze_key(ctx.root, day), ctx.settings.tmp_dir
    )
    return {"url": url, "sha256": sha, "size_bytes": size}


def _silver(ctx: Context, day: date) -> dict[str, Any]:
    with ctx.filesystem.open_input_file(bronze_key(ctx.root, day)) as raw:
        with zipfile.ZipFile(raw) as archive:
            members = [m for m in archive.namelist() if m.lower().endswith(".csv")]
            if len(members) != 1:
                raise source.SourceError(f"{day}: expected one CSV in the ZIP, found {members}")
            with archive.open(members[0]) as head_stream:
                head = head_stream.read(4096)
            with archive.open(members[0]) as stream:
                table, stats = silver.build_silver(stream, head, day, ctx.settings.source_tz)
    write_parquet(ctx.filesystem, silver_key(ctx.root, day), table)
    return {
        "rows_read": stats.rows_read,
        "rows_malformed": stats.rows_malformed,
        "rows_duplicate": stats.rows_duplicate,
        "rows_quarantined": stats.rows_quarantined,
        "rows_silver": stats.rows_written,
    }


def _previous_state(ctx: Context, day: date, key: str, what: str) -> pa.Table | None:
    """State left by the previous day (None for the very first day of the history)."""
    if day <= ctx.settings.start_date:
        return None
    if not exists(ctx.filesystem, key):
        raise MissingPredecessorError(f"{day}: {what} of the previous day is missing")
    return read_parquet(ctx.filesystem, key)


def _gold(ctx: Context, day: date) -> dict[str, Any]:
    settings = ctx.settings
    yesterday = day - timedelta(days=1)
    carry = _previous_state(ctx, day, gold_state_key(ctx.root, yesterday), "last-seen state")
    today = read_parquet(ctx.filesystem, silver_key(ctx.root, day), gold.SELECTION_COLUMNS)
    rows = gold.select_vessel_rows(today, settings.vessel_mobile_types)
    features = gold.compute_features(
        rows, carry, settings.gap_threshold_s, settings.jump_speed_knots
    )
    write_parquet(ctx.filesystem, gold_key(ctx.root, day), features)
    write_parquet(ctx.filesystem, gold_vessel_day_key(ctx.root, day), gold.vessel_day(features))
    seen = rows if carry is None else pa.concat_tables([carry, rows])
    write_parquet(ctx.filesystem, gold_state_key(ctx.root, day), gold.last_per_vessel(seen))
    return {"rows_gold": features.num_rows}


_EVENT_COLUMNS = [
    "ts_utc", "mmsi", "latitude", "longitude", "sog", "prev_ts_utc", "prev_latitude",
    "prev_longitude", "dt_prev_s", "distance_prev_m", "calculated_speed_kn", "is_ais_gap",
]  # fmt: skip
_IDENTITY_COLUMNS = [
    "mmsi", "ts_utc", "name", "callsign", "imo", "ship_type", "mobile_type", "quality_flags",
]  # fmt: skip


def _events(ctx: Context, day: date) -> dict[str, Any]:
    settings = ctx.settings
    features = read_parquet(ctx.filesystem, gold_key(ctx.root, day), _EVENT_COLUMNS)
    dark = events.dark_events(features, settings.gap_threshold_s)
    sts = events.sts_candidates(
        features,
        bin_s=settings.sts_bin_s,
        max_distance_m=settings.sts_max_distance_m,
        max_sog_kn=settings.sts_max_sog_kn,
        min_duration_s=settings.sts_min_duration_s,
    )
    previous = _previous_state(
        ctx, day, identity_state_key(ctx.root, day - timedelta(days=1)), "identity state"
    )
    silver_rows = read_parquet(ctx.filesystem, silver_key(ctx.root, day), _IDENTITY_COLUMNS)
    identity = events.identity_day(silver_rows, settings.vessel_mobile_types)
    changes = events.identity_events(identity, previous, day)
    for kind, table in (("dark", dark), ("sts", sts), ("identity", changes)):
        write_parquet(ctx.filesystem, events_key(ctx.root, kind, day), table)
    state = events.next_identity_state(previous, identity, day)
    write_parquet(ctx.filesystem, identity_state_key(ctx.root, day), state)
    return {"rows_events": dark.num_rows + sts.num_rows + changes.num_rows}


_EVENT_TABLES = (
    ("dark", "dark_events"),
    ("sts", "sts_candidates"),
    ("identity", "identity_events"),
)


def _load(ctx: Context, day: date) -> dict[str, Any]:
    if ctx.engine is None:
        raise RuntimeError("DATABASE_URL is not set: cannot load the daily aggregates")
    aggregates = read_parquet(ctx.filesystem, gold_vessel_day_key(ctx.root, day))
    serving.replace_day(ctx.engine, day, aggregates)
    for kind, table_name in _EVENT_TABLES:
        table = read_parquet(ctx.filesystem, events_key(ctx.root, kind, day))
        serving.replace_day_table(ctx.engine, table_name, day, table)
    return {}


def _outputs(ctx: Context, day: date) -> dict[str, Callable[[], bool]]:
    return {
        "bronze": lambda: exists(ctx.filesystem, bronze_key(ctx.root, day)),
        "silver": lambda: exists(ctx.filesystem, silver_key(ctx.root, day)),
        "gold": lambda: all(
            exists(ctx.filesystem, key(ctx.root, day))
            for key in (gold_key, gold_vessel_day_key, gold_state_key)
        ),
        "events": lambda: (
            exists(ctx.filesystem, identity_state_key(ctx.root, day))
            and all(exists(ctx.filesystem, events_key(ctx.root, k, day)) for k, _ in _EVENT_TABLES)
        ),
        "load": lambda: True,
    }


def process_day(ctx: Context, day: date, force: bool = False) -> dict[str, str]:
    """Run the missing layers of a day, in order, and record each outcome.

    A layer is skipped when the manifest says ok and its output exists; once a layer has run,
    every later layer of the day runs too (its input changed). A failure is recorded in the
    manifest, then re-raised.

    Args:
        ctx: Run context.
        day: Archive day.
        force: Redo every layer, even the ones marked ok.

    Returns:
        "ran" or "skipped" for each layer.
    """
    steps = {
        "bronze": _bronze,
        "silver": _silver,
        "gold": _gold,
        "events": _events,
        "load": _load,
    }
    present = _outputs(ctx, day)
    outcome: dict[str, str] = {}
    stale = force
    for layer, step in steps.items():
        record = ctx.manifest.get(day) or {}
        if not stale and record.get(f"{layer}_status") == "ok" and present[layer]():
            outcome[layer] = "skipped"
            continue
        stale = True
        try:
            fields = step(ctx, day)
        except Exception as exc:
            ctx.manifest.mark(
                day,
                failed=True,
                last_error=f"{layer}: {exc}"[:2000],
                **{f"{layer}_status": "failed"},
            )
            logger.error("dma %s %s failed: %s", day, layer, exc)
            raise
        ctx.manifest.mark(
            day, last_error=None, code_version=CODE_VERSION, **{f"{layer}_status": "ok"}, **fields
        )
        outcome[layer] = "ran"
    return outcome


def backfill(
    ctx: Context,
    start: date,
    end: date,
    *,
    force: bool = False,
    continue_on_error: bool = False,
) -> dict[str, list[date]]:
    """Process every day of [start, end] in order, resuming from the manifest.

    Args:
        ctx: Run context.
        start: First day (inclusive).
        end: Last day (inclusive).
        force: Redo days already complete.
        continue_on_error: Keep going after a failed day (by default the run stops at the
            first failure so the hole stays visible and the next run resumes there).

    Returns:
        The days "done", "skipped" (already complete) and "failed".
    """
    result: dict[str, list[date]] = {"done": [], "skipped": [], "failed": []}
    day = start
    while day <= end:
        try:
            outcome = process_day(ctx, day, force=force)
        except Exception:
            result["failed"].append(day)
            if not continue_on_error:
                break
        else:
            key = "skipped" if set(outcome.values()) == {"skipped"} else "done"
            result[key].append(day)
        day += timedelta(days=1)
    return result


def daily(ctx: Context, target: date) -> dict[str, str]:
    """Process one day after checking that every earlier day of the history is complete.

    Args:
        ctx: Run context.
        target: The day to process (normally yesterday).

    Returns:
        The outcome of each layer for ``target``.

    Raises:
        ContinuityError: If a day between the start date and ``target`` is incomplete, which
            means the backfill is unfinished or a day failed; nothing is processed then.
    """
    gap = ctx.manifest.first_gap(ctx.settings.start_date, target - timedelta(days=1))
    if gap is not None:
        raise ContinuityError(f"history incomplete from {gap}: run backfill before daily")
    return process_day(ctx, target)
