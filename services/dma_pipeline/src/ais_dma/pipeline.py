"""One archive day through bronze -> silver -> gold -> events -> load, and the two run modes.

``backfill`` walks the whole history; ``daily`` processes yesterday after checking that the
history is contiguous. Both call ``process_day``, so the daily run enriches the Gold ML table
exactly as the backfill did. Every layer is idempotent (a partition is replaced as a whole) and
the manifest records what is done, so an interrupted run resumes where it stopped.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import IO, Any

import httpx
import pyarrow as pa
import pyarrow.compute as pc
import sqlalchemy as sa
from pyarrow import fs

from services.dma_pipeline.src.ais_dma import (
    events,
    gold,
    serving,
    silver,
    source,
    sts,
    weather,
)
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import (
    exists,
    read_parquet,
    write_parquet,
    write_parquet_parts,
)
from services.dma_pipeline.src.ais_dma.layout import (
    bronze_key,
    events_key,
    gold_key,
    gold_state_key,
    gold_vessel_day_key,
    gold_weather_key,
    identity_state_key,
    scores_key,
    silver_key,
    vessel_hour_key,
    weather_cache_key,
)
from services.dma_pipeline.src.ais_dma.manifest import Manifest
from services.dma_pipeline.src.ais_dma.ml import features as ml_features
from services.dma_pipeline.src.ais_dma.ml import scoring

CODE_VERSION = "dma-3"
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
    archives: dict[date, source.Archive] = field(default_factory=dict)
    models: dict[tuple[str, str], scoring.LoadedModel] = field(default_factory=dict)
    scratch: Path | None = None
    today: date = field(default_factory=lambda: datetime.now(UTC).date())


def _download(ctx: Context, day: date) -> source.Archive:
    """Download the archive of a day into the run's scratch directory."""
    if ctx.scratch is None:
        raise RuntimeError("no scratch directory: archives are only downloaded by process_day")
    client = ctx.http or source.make_client()
    url = source.archive_url(ctx.settings, day)
    archive = source.download_archive(client, url, ctx.scratch / f"aisdk-{day:%Y-%m-%d}.zip")
    ctx.archives[day] = archive
    return archive


def _bronze(ctx: Context, day: date) -> dict[str, Any]:
    """Download and verify the archive; record its fingerprints (the ZIP itself is not kept).

    Args:
        ctx: Run context.
        day: Archive day.

    Returns:
        The manifest fields of the archive.
    """
    archive = _download(ctx, day)
    if ctx.settings.keep_archives:
        source.keep_archive(archive, ctx.filesystem, bronze_key(ctx.root, day))
    return {
        "url": archive.url,
        "sha256": archive.sha256,
        "size_bytes": archive.size_bytes,
        "etag": archive.etag,
        "crc64nvme": archive.crc64nvme,
    }


def _open_archive(ctx: Context, day: date) -> IO[bytes]:
    """Readable ZIP of a day: from this run, the store, or downloaded again and checked.

    Args:
        ctx: Run context.
        day: Archive day.

    Returns:
        A binary file object positioned at the start of the ZIP.

    Raises:
        source.SourceError: If a new download differs from the SHA-256 in the manifest.
    """
    if day in ctx.archives:
        return ctx.archives[day].local_path.open("rb")
    stored = bronze_key(ctx.root, day)
    if ctx.settings.keep_archives and exists(ctx.filesystem, stored):
        return ctx.filesystem.open_input_file(stored)
    expected = (ctx.manifest.get(day) or {}).get("sha256")
    archive = _download(ctx, day)
    if expected and archive.sha256 != expected:
        raise source.SourceError(
            f"{archive.url}: SHA-256 {archive.sha256} differs from the manifest ({expected}); "
            "the source changed, rerun the day with --force"
        )
    return archive.local_path.open("rb")


def _silver(ctx: Context, day: date) -> dict[str, Any]:
    with _open_archive(ctx, day) as raw:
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
    del today  # the filtered rows are a copy: free the Silver day before the features
    per_vessel: list[pa.Table] = []
    rows_gold = 0

    def written(slices: Iterator[pa.Table]) -> Iterator[pa.Table]:
        # A vessel lies in one slice only: the per-slice aggregates put together are the day's
        nonlocal rows_gold
        for features in slices:
            rows_gold += features.num_rows
            per_vessel.append(gold.vessel_day(features))
            yield features

    slices = gold.feature_slices(rows, carry, settings.gap_threshold_s, settings.jump_speed_knots)
    write_parquet_parts(
        ctx.filesystem, gold_key(ctx.root, day), gold.FEATURE_SCHEMA, written(slices)
    )
    vessel_day = pa.concat_tables(per_vessel)
    write_parquet(ctx.filesystem, gold_vessel_day_key(ctx.root, day), vessel_day)
    seen = rows if carry is None else pa.concat_tables([carry, rows])
    write_parquet(ctx.filesystem, gold_state_key(ctx.root, day), gold.last_per_vessel(seen))
    return {"rows_gold": rows_gold}


_EVENT_COLUMNS = [
    "ts_utc", "mmsi", "latitude", "longitude", "sog", "prev_ts_utc", "prev_latitude",
    "prev_longitude", "dt_prev_s", "distance_prev_m", "calculated_speed_kn", "is_ais_gap",
    "nav_status", "heading", "ship_type", "length", "draught", "quality_flags",
    "is_position_jump",
]  # fmt: skip
_IDENTITY_COLUMNS = [
    "mmsi", "ts_utc", "name", "callsign", "imo", "ship_type", "mobile_type", "quality_flags",
]  # fmt: skip


def sts_params(settings: DmaSettings) -> sts.StsParams:
    """Thresholds of the STS detector, from the settings.

    Args:
        settings: Pipeline settings.

    Returns:
        The detector parameters.
    """
    return sts.StsParams(
        bin_s=settings.sts_bin_s,
        max_distance_m=settings.sts_max_distance_m,
        max_sog_kn=settings.sts_max_sog_kn,
        min_duration_s=settings.sts_min_duration_s,
        max_sync_s=settings.sts_max_sync_s,
        max_heading_diff_deg=settings.sts_max_heading_diff_deg,
        min_aligned_share=settings.sts_min_aligned_share,
        max_distance_std_m=settings.sts_max_distance_std_m,
        max_bearing_std_deg=settings.sts_max_bearing_std_deg,
        max_jump_share=settings.sts_max_jump_share,
        service_ship_types=settings.sts_service_ship_types,
        max_moored_share=settings.sts_max_stationary_share,
        bunker_max_length_m=settings.sts_bunker_max_length_m,
        bunker_max_duration_s=settings.sts_bunker_max_duration_s,
        draught_change_m=settings.sts_draught_change_m,
        dark_window_s=settings.sts_dark_window_s,
    )


def _events(ctx: Context, day: date) -> dict[str, Any]:
    settings = ctx.settings
    features = read_parquet(ctx.filesystem, gold_key(ctx.root, day), _EVENT_COLUMNS)
    dark = events.dark_events(features, settings.gap_threshold_s)
    params = sts_params(settings)
    ports = events.port_cells(features, settings.sts_port_cell_deg, settings.sts_port_min_moored)
    candidates = sts.assess(
        sts.detect(features, params),
        features,
        ports=ports,
        port_cell_deg=settings.sts_port_cell_deg,
        params=params,
    )
    del features  # done with Gold: free it before the Silver day is read for the identity
    previous = _previous_state(
        ctx, day, identity_state_key(ctx.root, day - timedelta(days=1)), "identity state"
    )
    silver_rows = read_parquet(ctx.filesystem, silver_key(ctx.root, day), _IDENTITY_COLUMNS)
    identity = events.identity_day(silver_rows, settings.vessel_mobile_types)
    changes = events.identity_events(identity, previous, day)
    for kind, table in (("dark", dark), ("sts", candidates), ("identity", changes)):
        write_parquet(ctx.filesystem, events_key(ctx.root, kind, day), table)
    state = events.next_identity_state(previous, identity, day)
    write_parquet(ctx.filesystem, identity_state_key(ctx.root, day), state)
    return {"rows_events": dark.num_rows + candidates.num_rows + changes.num_rows}


def _refresh_cache(
    ctx: Context, source_def: weather.WeatherSource, cells: list[tuple[int, int]], day: date
) -> pa.Table:
    """Cached hours of the day's month for a source, fetching the stale cells first.

    A refused request (outage) is logged and leaves the cache as it is: the missing hours show
    up as ``<source>_missing`` and the day is re-enriched later. A spent quota fails the day
    instead: an old day with partial weather is final, so it would never get the hours.

    Args:
        ctx: Run context.
        source_def: Weather source.
        cells: Cells needed by the day.
        day: Day to cover.

    Returns:
        The cached rows of the month (after the update).
    """
    settings = ctx.settings
    key = weather_cache_key(ctx.root, source_def.name, day, settings.weather_grid_deg)
    cache = (
        read_parquet(ctx.filesystem, key)
        if exists(ctx.filesystem, key)
        else weather.cache_schema(source_def).empty_table()
    )
    if settings.weather_cache_only:
        return cache
    windows: dict[tuple[date, date], list[tuple[int, int]]] = {}
    today = datetime.now(UTC).date()
    for cell, last_hour in weather.stale_cells(cache, cells, day).items():
        windows.setdefault(weather.fetch_window(day, last_hour, today), []).append(cell)
    client = ctx.http or source.make_client()
    for (first, last), stale in sorted(windows.items()):
        try:
            fetched = weather.fetch_cells(
                client, source_def, stale, first, last, settings.weather_grid_deg
            )
        except weather.WeatherQuotaError:
            raise
        except (weather.WeatherSourceError, httpx.HTTPError) as exc:
            logger.warning("weather %s %s: %s", source_def.name, day, exc)
            break
        fresh = weather.drop_unpublished(fetched, source_def, settings.weather_lag_days)
        cache = weather.merge_cache(cache, fresh)
        write_parquet(ctx.filesystem, key, cache)
    return cache


def _weather(ctx: Context, day: date) -> dict[str, Any]:
    """Join the weather valid at or before each observation (status ``partial`` if gaps).

    With ``weather_bbox`` only the cells inside it are asked, and only the observations inside
    it count as missing.
    """
    settings = ctx.settings
    if not settings.weather_sources:
        return {"status": "disabled"}
    features = read_parquet(
        ctx.filesystem, gold_key(ctx.root, day), ["mmsi", "ts_utc", "latitude", "longitude"]
    )
    keys = weather.observation_keys(features, settings.weather_grid_deg)
    bbox = settings.weather_bbox
    cells = weather.cells_of(keys if bbox is None else keys.filter(weather.in_bbox(keys, bbox)))
    caches = {
        name: _refresh_cache(
            ctx, weather.served_by(weather.SOURCES[name], settings.weather_api_url), cells, day
        )
        for name in settings.weather_sources
    }
    joined = weather.join_weather(keys, caches)
    write_parquet(ctx.filesystem, gold_weather_key(ctx.root, day), joined)
    counted = joined if bbox is None else joined.filter(weather.in_bbox(joined, bbox))
    missing = 0
    for name in settings.weather_sources:
        missing += pc.sum(pc.cast(counted[f"{name}_missing"], pa.int64())).as_py() or 0
    return {"status": "partial" if missing else "ok", "rows_weather_missing": missing}


_EVENT_TABLES = (
    ("dark", "dark_events"),
    ("sts", "sts_candidates"),
    ("identity", "identity_events"),
)


def _features(ctx: Context, day: date) -> dict[str, Any]:
    """Vessel-hour features of the day (AIS, and weather when the layer is enabled)."""
    gold_rows = read_parquet(ctx.filesystem, gold_key(ctx.root, day), ml_features.GOLD_COLUMNS)
    weather_path = gold_weather_key(ctx.root, day)
    weather_rows = None
    if ctx.settings.weather_sources and exists(ctx.filesystem, weather_path):
        weather_rows = read_parquet(ctx.filesystem, weather_path, ml_features.WEATHER_COLUMNS)
    table = ml_features.vessel_hours(gold_rows, weather_rows)
    write_parquet(ctx.filesystem, vessel_hour_key(ctx.root, day), table)
    return {"rows_vessel_hours": table.num_rows}


def _model(ctx: Context, kind: str) -> scoring.LoadedModel | None:
    """The pinned version of a model, loaded and checked once per run."""
    settings = ctx.settings
    forest = kind == "iforest"
    version = settings.iforest_version if forest else settings.sequence_version
    if not version:
        return None
    if (kind, version) not in ctx.models:
        loader = scoring.load_iforest if forest else scoring.load_sequence
        ctx.models[(kind, version)] = loader(
            ctx.filesystem,
            ctx.root,
            settings.model_zone,
            version,
            settings.iforest_sha256 if forest else settings.sequence_sha256,
            settings.require_model_digest,
        )
    return ctx.models[(kind, version)]


def _score(ctx: Context, day: date) -> dict[str, Any]:
    """Anomaly scores of every vessel-hour with the pinned versions (``disabled`` if none)."""
    forest, seq = _model(ctx, "iforest"), _model(ctx, "sequence")
    if forest is None and seq is None:
        return {"status": "disabled"}
    today = read_parquet(ctx.filesystem, vessel_hour_key(ctx.root, day))
    previous_key = vessel_hour_key(ctx.root, day - timedelta(days=1))
    previous = (
        read_parquet(ctx.filesystem, previous_key) if exists(ctx.filesystem, previous_key) else None
    )
    scores = scoring.score_day(ctx.settings.model_zone, today, previous, forest, seq)
    write_parquet(ctx.filesystem, scores_key(ctx.root, day), scores)
    alerts = sum(
        1
        for a, b in zip(scores["iforest_alert"].to_pylist(), scores["sequence_alert"].to_pylist(),
                        strict=True)
        if a or b
    )  # fmt: skip
    versions = f"iforest={ctx.settings.iforest_version};sequence={ctx.settings.sequence_version}"
    return {"rows_alerts": alerts, "model_versions": versions}


def _load(ctx: Context, day: date) -> dict[str, Any]:
    if ctx.engine is None:
        raise RuntimeError("DATABASE_URL is not set: cannot load the daily aggregates")
    aggregates = read_parquet(ctx.filesystem, gold_vessel_day_key(ctx.root, day))
    serving.replace_day(ctx.engine, day, aggregates)
    for kind, table_name in _EVENT_TABLES:
        table = read_parquet(ctx.filesystem, events_key(ctx.root, kind, day))
        serving.replace_day_table(ctx.engine, table_name, day, table)
    if exists(ctx.filesystem, scores_key(ctx.root, day)):
        per_vessel = scoring.vessel_day_scores(
            read_parquet(ctx.filesystem, scores_key(ctx.root, day))
        )
        serving.replace_day_table(ctx.engine, "vessel_scores_day", day, per_vessel, key="mmsi")
    return {}


_DETAIL_LAYERS = ("silver", "gold", "events", "weather", "features")


def _purged(ctx: Context, day: date) -> bool:
    return (ctx.manifest.get(day) or {}).get("detail_status") == "purged"


def _detail_keys(ctx: Context, day: date) -> list[str]:
    """Bulky per-observation partitions, removed once the day is complete (decision of
    2026-12-06: ~490 MB a day, more than the disk holds over the history)."""
    return [silver_key(ctx.root, day), gold_key(ctx.root, day), gold_weather_key(ctx.root, day)]


def _purge_detail(ctx: Context, day: date) -> bool:
    """Delete the detail partitions of a complete day; keep vessel-hours, events, scores, states.

    Returns:
        True when the day was purged (every layer ok or disabled), False otherwise.
    """
    record = ctx.manifest.get(day) or {}
    if ctx.settings.keep_detail or not all(_done(ctx, day, layer, record) for layer in STEP_ORDER):
        return False
    for key in _detail_keys(ctx, day):
        if exists(ctx.filesystem, key):
            ctx.filesystem.delete_file(key)
    ctx.manifest.mark(day, detail_status="purged")
    return True


def _outputs(ctx: Context, day: date) -> dict[str, Callable[[], bool]]:
    purged = _purged(ctx, day)
    return {
        "bronze": lambda: (
            not ctx.settings.keep_archives or exists(ctx.filesystem, bronze_key(ctx.root, day))
        ),
        "silver": lambda: purged or exists(ctx.filesystem, silver_key(ctx.root, day)),
        "gold": lambda: all(
            exists(ctx.filesystem, key(ctx.root, day))
            for key in (gold_vessel_day_key, gold_state_key, *(() if purged else (gold_key,)))
        ),
        "events": lambda: (
            exists(ctx.filesystem, identity_state_key(ctx.root, day))
            and all(exists(ctx.filesystem, events_key(ctx.root, k, day)) for k, _ in _EVENT_TABLES)
        ),
        "weather": lambda: (
            purged
            or not ctx.settings.weather_sources
            or exists(ctx.filesystem, gold_weather_key(ctx.root, day))
        ),
        "features": lambda: exists(ctx.filesystem, vessel_hour_key(ctx.root, day)),
        "score": lambda: (
            not (ctx.settings.iforest_version or ctx.settings.sequence_version)
            or exists(ctx.filesystem, scores_key(ctx.root, day))
        ),
        "load": lambda: True,
    }


def process_day(
    ctx: Context, day: date, force: bool = False, group: int | None = None
) -> dict[str, str]:
    """Run the missing layers of a day, in order, and record each outcome.

    A layer is skipped when the manifest says ok and its output exists; once a layer has run,
    every later layer of the day runs too (its input changed). A failure is recorded in the
    manifest, then re-raised.

    Args:
        ctx: Run context.
        day: Archive day.
        force: Redo every layer, even the ones marked ok.
        group: Index in STEP_GROUPS of the only layers to run (None: all of them). When a
            layer of the group runs, the layers after the group are set back to pending, so
            that the processes of the next groups run them.

    Returns:
        "ran" or "skipped" for each layer of the day, or of the group.
    """
    steps = {
        "bronze": _bronze,
        "silver": _silver,
        "gold": _gold,
        "events": _events,
        "weather": _weather,
        "features": _features,
        "score": _score,
        "load": _load,
    }
    scratch = Path(tempfile.mkdtemp(prefix="dma-", dir=ctx.settings.tmp_dir))
    ctx.scratch = scratch
    try:
        if group is not None:
            steps = {layer: steps[layer] for layer in STEP_GROUPS[group]}
        return _run_layers(ctx, day, steps, force)
    finally:
        ctx.archives.pop(day, None)
        ctx.scratch = None
        shutil.rmtree(scratch, ignore_errors=True)


STEP_ORDER = ("bronze", "silver", "gold", "events", "weather", "features", "score", "load")
# Layers run by one process when a day is split across processes. Bronze and Silver stay
# together: the downloaded ZIP only lives in the process that downloaded it.
STEP_GROUPS = (
    ("bronze", "silver"), ("gold",), ("events",), ("weather",), ("features",), ("score",),
    ("load",),
)  # fmt: skip
DayRunner = Callable[["Context", date, bool], dict[str, str]]
_DONE = {"ok", "disabled"}


def _done(ctx: Context, day: date, layer: str, record: dict[str, Any]) -> bool:
    """Whether a layer of a day needs no more run.

    A partial weather (not yet published, or a cell the source has no data for) is redone by
    every run while the daily run may still complete it, ``weather_refresh_days``; past that
    it is final. Without this bound, every partial day of a backfill kept its detail until the
    store was full (2025-06-30: 90 days, 55 GB) and was redone at every restart.

    Args:
        ctx: Run context.
        day: Archive day.
        layer: Layer name.
        record: Manifest row of the day.

    Returns:
        True when the layer is ok, disabled, or partial weather older than the window.
    """
    status = record.get(f"{layer}_status")
    if status in _DONE:
        return True
    window_start = ctx.today - timedelta(days=ctx.settings.weather_refresh_days)
    return layer == "weather" and status == "partial" and day < window_start


def _run_layers(
    ctx: Context,
    day: date,
    steps: dict[str, Callable[[Context, date], dict]],
    force: bool,
) -> dict[str, str]:
    """Run the layers of ``process_day`` in order (see there), then purge the detail."""
    present = _outputs(ctx, day)
    outcome: dict[str, str] = {}
    stale = force or _needs_detail_again(ctx, day, present)
    if stale and _purged(ctx, day):
        ctx.manifest.mark(day, detail_status="kept")
    for layer, step in steps.items():
        record = ctx.manifest.get(day) or {}
        done = _done(ctx, day, layer, record)
        if not stale and done and present[layer]():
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
        status = fields.pop("status", "ok")
        ctx.manifest.mark(
            day, last_error=None, code_version=CODE_VERSION, **{f"{layer}_status": status}, **fields
        )
        outcome[layer] = "ran"
    later = STEP_ORDER[STEP_ORDER.index(layer) + 1 :]
    if stale and later and len(steps) < len(STEP_ORDER):
        # Run as one group of a day split across processes: the later groups must redo
        # their layers, and only the manifest tells their processes so.
        ctx.manifest.mark(day, **{f"{name}_status": "pending" for name in later})
    _purge_detail(ctx, day)
    return outcome


def _needs_detail_again(ctx: Context, day: date, present: dict[str, Callable[[], bool]]) -> bool:
    """True when a purged day must recompute a layer that reads the detail partitions:
    the whole day is then replayed from the download (checked against its SHA-256)."""
    if not _purged(ctx, day):
        return False
    record = ctx.manifest.get(day) or {}
    for layer in STEP_ORDER:
        if _done(ctx, day, layer, record) and present[layer]():
            continue
        return layer in _DETAIL_LAYERS
    return False


def is_complete(ctx: Context, day: date) -> bool:
    """True when every layer of the day is done (see ``_done``) and its output is there.

    Args:
        ctx: Run context.
        day: Archive day.

    Returns:
        Whether ``process_day`` would skip every layer of the day.
    """
    record = ctx.manifest.get(day) or {}
    present = _outputs(ctx, day)
    return all(_done(ctx, day, layer, record) and present[layer]() for layer in STEP_ORDER)


def backfill(
    ctx: Context,
    start: date,
    end: date,
    *,
    force: bool = False,
    continue_on_error: bool = False,
    run_day: DayRunner = process_day,
) -> dict[str, list[date]]:
    """Process every day of [start, end] in order, resuming from the manifest.

    Args:
        ctx: Run context.
        start: First day (inclusive).
        end: Last day (inclusive).
        force: Redo days already complete.
        continue_on_error: Keep going after a failed day (by default the run stops at the
            first failure so the hole stays visible and the next run resumes there).
        run_day: Processes one day (``process_day`` in this process by default).

    Returns:
        The days "done", "skipped" (already complete) and "failed".
    """
    result: dict[str, list[date]] = {"done": [], "skipped": [], "failed": []}
    day = start
    while day <= end:
        if not force and is_complete(ctx, day):
            result["skipped"].append(day)
            day += timedelta(days=1)
            continue
        try:
            outcome = run_day(ctx, day, force)
        except Exception:
            result["failed"].append(day)
            if not continue_on_error:
                break
        else:
            key = "skipped" if set(outcome.values()) == {"skipped"} else "done"
            result[key].append(day)
        # The allocator keeps freed pages (about 1 GB after a day): hand them back so that
        # days do not pile up in one long backfill process.
        pa.default_memory_pool().release_unused()
        day += timedelta(days=1)
    return result


def daily(ctx: Context, target: date, run_day: DayRunner = process_day) -> dict[str, str]:
    """Process one day after checking that every earlier day of the history is complete.

    Args:
        ctx: Run context.
        target: The day to process (normally yesterday).
        run_day: Processes one day (``process_day`` in this process by default).

    Returns:
        The outcome of each layer for ``target``.

    Raises:
        ContinuityError: If a day between the start date and ``target`` is incomplete, which
            means the backfill is unfinished or a day failed; nothing is processed then.
    """
    gap = ctx.manifest.first_gap(ctx.settings.start_date, target - timedelta(days=1))
    if gap is not None:
        raise ContinuityError(f"history incomplete from {gap}: run backfill before daily")
    outcome = run_day(ctx, target, False)
    since = target - timedelta(days=ctx.settings.weather_refresh_days)
    refresh_weather(ctx, since, target - timedelta(days=1), run_day)
    return outcome


def rescore(
    ctx: Context, start: date, end: date, run_day: DayRunner = process_day
) -> dict[str, list[date]]:
    """Score again [start, end] with the versions pinned now (after a new pin or a rollback).

    Args:
        ctx: Run context.
        start: First day (inclusive).
        end: Last day (inclusive).
        run_day: Processes one day (``process_day`` in this process by default).

    Returns:
        The days "done", "skipped" and "failed", as ``backfill``.
    """
    day = start
    while day <= end:
        if ctx.manifest.get(day):
            ctx.manifest.mark(day, score_status="pending")
        day += timedelta(days=1)
    return backfill(ctx, start, end, continue_on_error=True, run_day=run_day)


def refresh_weather(
    ctx: Context, start: date, end: date, run_day: DayRunner = process_day
) -> dict[date, str]:
    """Redo the weather (and the load) of the days of [start, end] whose weather is partial.

    Args:
        ctx: Run context.
        start: First day (inclusive).
        end: Last day (inclusive).
        run_day: Processes one day (``process_day`` in this process by default).

    Returns:
        The new weather status of each day retried.
    """
    result = {}
    for day in ctx.manifest.days_with_status("weather", "partial", start, end):
        try:
            run_day(ctx, day, False)
        except Exception as exc:  # one bad day must not stop the re-enrichment of the others
            logger.error("dma %s weather refresh failed: %s", day, exc)
        result[day] = (ctx.manifest.get(day) or {}).get("weather_status", "failed")
    return result
