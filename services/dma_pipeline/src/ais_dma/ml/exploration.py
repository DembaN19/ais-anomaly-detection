"""Exploration of the model inputs of a zone, before any cleaning or training.

It answers, with numbers stored in a report, the questions a cleaning rule must be justified
by: how often each feature is missing or zero, how it is spread, which values are physically
impossible, how many hours carry AIS quality problems, how those hours differ
from the clean ones, how many hours each vessel has, and which features say the same thing.

The vessel-hour rows are sampled per day (``sample_per_day``); the hours per vessel are counted
on the full days. The per-position quality bits are not profiled: the observation partitions
are deleted once a day is complete, only the hourly flag rate remains.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma.ml import features
from services.dma_pipeline.src.ais_dma.ml.zones import Split, ZoneConfig
from services.dma_pipeline.src.ais_dma.pipeline import Context

NUMERIC = [*features.AIS_FEATURES, *features.WEATHER_FEATURES]
QUANTILES = (0.01, 0.25, 0.5, 0.75, 0.99)
# Values no vessel can produce: they come from the receivers or the transponders, not from a
# behaviour, and an anomaly model would learn them as behaviour.
IMPLAUSIBLE = {
    "sog_max_over_60kn": ("sog_max", 60.0),
    "calc_speed_max_over_80kn": ("calc_speed_max", 80.0),
    "rot_abs_mean_over_720": ("rot_abs_mean", 720.0),
}
CORRELATED = 0.9
STATIONARY_KNOTS = 0.5  # below, the GPS course over ground is jitter, not a heading
COURSE_FEATURES = ("course_change_rate_mean", "course_change_max_deg", "heading_cog_diff_mean")


@dataclass
class _Accumulator:
    """What is gathered day by day (sampled rows, vessel hour counts, days read)."""

    matrices: list[np.ndarray] = field(default_factory=list)
    hours_per_vessel: dict[int, int] = field(default_factory=dict)
    days: int = 0


def _days(split: Split, step: int) -> list[date]:
    count = (split.end - split.start).days + 1
    return [split.start + timedelta(days=d) for d in range(0, count, step)]


def _read_vessel_hours(ctx: Context, zone: ZoneConfig, day: date) -> pa.Table | None:
    from services.dma_pipeline.src.ais_dma.ml.training import read_day  # noqa: PLC0415

    columns = ["mmsi", "hour_ts", *NUMERIC, "latitude_mean", "longitude_mean"]
    return read_day(ctx, zone, day, columns)


def _gather(
    ctx: Context, zone: ZoneConfig, split: Split, step: int, sample_per_day: int, seed: int
) -> _Accumulator:
    """Read the days of the period: sampled feature rows and hours per vessel."""
    rng = np.random.default_rng(seed)
    acc = _Accumulator()
    for day in _days(split, step):
        table = _read_vessel_hours(ctx, zone, day)
        if table is None or table.num_rows == 0:
            continue
        acc.days += 1
        counts = pc.value_counts(table["mmsi"])
        vessels, hours = counts.field("values").to_pylist(), counts.field("counts").to_pylist()
        for mmsi, n in zip(vessels, hours, strict=True):
            acc.hours_per_vessel[mmsi] = acc.hours_per_vessel.get(mmsi, 0) + n
        if table.num_rows > sample_per_day:
            table = table.take(np.sort(rng.choice(table.num_rows, sample_per_day, replace=False)))
        acc.matrices.append(features.to_matrix(table, NUMERIC))
    return acc


def describe(x: np.ndarray, names: list[str]) -> dict[str, dict[str, float]]:
    """Missing share, zero share and quantiles of each column.

    Args:
        x: Rows by features (NaN for missing).
        names: Column names.

    Returns:
        Per feature: ``missing``, ``zero``, ``q01`` … ``q99``, ``max`` (None if all missing).
    """
    out = {}
    for j, name in enumerate(names):
        col = x[:, j]
        seen = col[~np.isnan(col)]
        stats: dict[str, float | None] = {
            "missing": float(np.mean(np.isnan(col))) if len(col) else 0.0,
            "zero": float(np.mean(seen == 0)) if len(seen) else None,
        }
        for q in QUANTILES:
            stats[f"q{int(q * 100):02d}"] = float(np.quantile(seen, q)) if len(seen) else None
        stats["max"] = float(seen.max()) if len(seen) else None
        out[name] = stats
    return out


def implausible(x: np.ndarray, names: list[str]) -> dict[str, float]:
    """Share of rows over each physical limit of ``IMPLAUSIBLE``.

    Args:
        x: Rows by features.
        names: Column names (must hold the limited features).

    Returns:
        Rule name to share of rows.
    """
    index = {n: i for i, n in enumerate(names)}
    with np.errstate(invalid="ignore"):
        return {
            rule: float(np.mean(x[:, index[col]] > limit)) if len(x) else 0.0
            for rule, (col, limit) in IMPLAUSIBLE.items()
        }


def quality_profile(x: np.ndarray, names: list[str]) -> dict[str, Any]:
    """How many hours carry AIS quality flags, and how they differ from clean hours.

    Args:
        x: Rows by features (with ``quality_flag_rate``).
        names: Column names.

    Returns:
        ``rate_bins`` (share of hours per flag-rate bin) and ``median_flagged_over_clean`` (per
        feature, median of the fully flagged hours divided by the median of the clean ones).
    """
    q = x[:, names.index("quality_flag_rate")]
    bins = {
        "clean (0)": q == 0,
        "some (0-0.5]": (q > 0) & (q <= 0.5),
        "most (0.5-1)": (q > 0.5) & (q < 1),
        "all (1)": q == 1,
    }
    ratios = {}
    for j, name in enumerate(names):
        if name == "quality_flag_rate":
            continue
        flagged = np.nanmedian(x[q == 1, j]) if (q == 1).any() else np.nan
        clean = np.nanmedian(x[q == 0, j]) if (q == 0).any() else np.nan
        usable = np.isfinite(flagged) and np.isfinite(clean) and clean != 0
        ratios[name] = float(flagged / clean) if usable else None
    return {
        "rate_bins": {k: float(v.mean()) for k, v in bins.items()},
        "median_flagged_over_clean": ratios,
    }


def _median(values: np.ndarray) -> float | None:
    """Median of the present values, None if there is none."""
    present = values[np.isfinite(values)]
    return float(np.median(present)) if len(present) else None


def stationary_noise(x: np.ndarray, names: list[str]) -> dict[str, Any]:
    """Course features of the hours at rest compared with the hours under way.

    The course over ground of a vessel that does not move is the direction of the GPS jitter:
    any course change measured then is noise, not a manoeuvre.

    Args:
        x: Rows by features (with ``sog_max`` and ``COURSE_FEATURES``).
        names: Column names.

    Returns:
        Share of hours at rest (``sog_max`` below ``STATIONARY_KNOTS``) and, per course
        feature, its median at rest and under way.
    """
    sog = x[:, names.index("sog_max")]
    with np.errstate(invalid="ignore"):
        rest, moving = sog < STATIONARY_KNOTS, sog >= STATIONARY_KNOTS
    medians = {}
    for name in COURSE_FEATURES:
        col = x[:, names.index(name)]
        medians[name] = {
            "at_rest": float(np.nanmedian(col[rest])) if np.isfinite(col[rest]).any() else None,
            "under_way": float(np.nanmedian(col[moving]))
            if np.isfinite(col[moving]).any()
            else None,
        }
    return {"share_at_rest": float(rest.mean()) if len(x) else 0.0, "course_medians": medians}


def redundant_pairs(x: np.ndarray, names: list[str], limit: int = 50_000) -> list[dict[str, Any]]:
    """Feature pairs whose Spearman correlation is above ``CORRELATED`` in absolute value.

    Args:
        x: Rows by features.
        names: Column names.
        limit: Rows used at most (ranks of a large sample).

    Returns:
        Pairs ``a``, ``b``, ``rho``, strongest first.
    """
    rows = x[np.all(~np.isnan(x), axis=1)][:limit]
    if len(rows) < 3:
        return []
    ranks = np.argsort(np.argsort(rows, axis=0), axis=0).astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        rho = np.corrcoef(ranks, rowvar=False)
    pairs = [
        {"a": names[i], "b": names[j], "rho": float(rho[i, j])}
        for i in range(len(names))
        for j in range(i + 1, len(names))
        if np.isfinite(rho[i, j]) and abs(rho[i, j]) >= CORRELATED
    ]
    return sorted(pairs, key=lambda p: -abs(p["rho"]))


def vessel_coverage(hours: dict[int, int]) -> dict[str, Any]:
    """Spread of the hours per vessel over the period.

    Args:
        hours: Vessel to number of vessel-hours.

    Returns:
        Vessel count, quantiles of hours per vessel, and the share of vessels (and of hours) of
        the vessels seen less than 24 hours, too short for a 24-hour window.
    """
    counts = np.array(list(hours.values()), dtype=float)
    if not len(counts):
        return {"vessels": 0}
    short = counts < 24
    return {
        "vessels": len(counts),
        "hours_q": {f"q{int(q * 100):02d}": float(np.quantile(counts, q)) for q in QUANTILES},
        "share_vessels_under_24h": float(short.mean()),
        "share_hours_of_vessels_under_24h": float(counts[short].sum() / counts.sum()),
    }


def explore(
    ctx: Context, zone: ZoneConfig, split: Split, day_step: int = 1, sample_per_day: int = 2000,
    seed: int = 0,
) -> dict[str, Any]:  # fmt: skip
    """Profile the model inputs of a period.

    Args:
        ctx: Run context (store).
        zone: Zone (bbox).
        split: Period to profile (the training period, before choosing cleaning rules).
        day_step: Read one day in ``day_step``.
        sample_per_day: Vessel-hour rows sampled per day for the feature statistics.
        seed: Sampling seed.

    Returns:
        The report (JSON-serialisable).

    Raises:
        ValueError: If no day of the period has vessel-hour rows.
    """
    acc = _gather(ctx, zone, split, day_step, sample_per_day, seed)
    if not acc.matrices:
        period = f"{split.start} - {split.end}"
        raise ValueError(f"{zone.zone_id}: no vessel-hour rows in {period}")
    x = np.concatenate(acc.matrices)
    return {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "zone_id": zone.zone_id,
        "period": [split.start.isoformat(), split.end.isoformat()],
        "days_read": acc.days,
        "rows_sampled": len(x),
        "features": describe(x, NUMERIC),
        "implausible": implausible(x, NUMERIC),
        "quality": quality_profile(x, NUMERIC),
        "stationary": stationary_noise(x, NUMERIC),
        "vessels": vessel_coverage(acc.hours_per_vessel),
        "redundant_pairs": redundant_pairs(x, NUMERIC),
    }
