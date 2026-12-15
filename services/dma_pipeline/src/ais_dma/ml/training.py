"""Training jobs, apart from the daily pipeline: read the Gold vessel-hour partitions of a zone,
split them by period (train < validation < test, no overlap), fit, and store a new version.

The daily pipeline never trains: it scores with the version pinned in its settings.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma.io import exists, read_parquet
from services.dma_pipeline.src.ais_dma.layout import vessel_hour_key
from services.dma_pipeline.src.ais_dma.ml import (
    cleaning,
    evaluation,
    features,
    iforest,
    registry,
    sequence,
    tracking,
    weather_context,
)
from services.dma_pipeline.src.ais_dma.ml.zones import Split, ZoneConfig
from services.dma_pipeline.src.ais_dma.pipeline import Context

logger = logging.getLogger(__name__)
REFERENCE_ROWS = 8


def feature_names(with_weather: bool) -> list[str]:
    """AIS features, plus the weather block when asked (comparison only)."""
    return features.AIS_FEATURES + (features.WEATHER_FEATURES if with_weather else [])


def _days(split: Split) -> list[date]:
    return [split.start + timedelta(days=k) for k in range((split.end - split.start).days + 1)]


def _in_bbox(table: pa.Table, bbox: tuple[float, float, float, float]) -> pa.Table:
    lon_min, lat_min, lon_max, lat_max = bbox
    lat, lon = table["latitude_mean"], table["longitude_mean"]
    keep = pc.and_(
        pc.and_(pc.greater_equal(lat, lat_min), pc.less_equal(lat, lat_max)),
        pc.and_(pc.greater_equal(lon, lon_min), pc.less_equal(lon, lon_max)),
    )
    return table.filter(pc.fill_null(keep, False))


def model_columns(names: list[str]) -> list[str]:
    """Columns a training job reads: keys, model inputs and the position of the zone filter."""
    return ["mmsi", "hour_ts", *names, "latitude_mean", "longitude_mean"]


def read_day(
    ctx: Context, zone: ZoneConfig, day: date, columns: list[str] | None = None
) -> pa.Table | None:
    """Vessel-hour rows of a day inside the zone, or None if the day was not processed.

    Args:
        ctx: Run context (store).
        zone: Zone (its bbox filters on the mean position).
        day: Day to read.
        columns: Columns to read (with ``latitude_mean`` / ``longitude_mean``); None reads all.

    Returns:
        The rows inside the zone, or None.
    """
    key = vessel_hour_key(ctx.root, day)
    if not exists(ctx.filesystem, key):
        return None
    return _in_bbox(read_parquet(ctx.filesystem, key, columns), zone.bbox)


def _sample(table: pa.Table, limit: int, rng: np.random.Generator) -> pa.Table:
    if table.num_rows <= limit:
        return table
    return table.take(np.sort(rng.choice(table.num_rows, limit, replace=False)))


def load_matrix(
    ctx: Context, zone: ZoneConfig, split: Split, seed: int, names: list[str]
) -> tuple[np.ndarray, pa.Table]:
    """Sampled model inputs of a period (at most ``max_rows_per_day`` per day), with their keys.

    Each day becomes its matrix as soon as it is read: a year of sampled Arrow rows takes about
    three times their size in the worker (allocator), the matrices only their own.

    Args:
        ctx: Run context (store).
        zone: Zone configuration (bbox, sampling).
        split: Period to read.
        seed: Sampling seed.
        names: Model inputs, in matrix column order.

    Returns:
        The float matrix (NaN for nulls) and its ``mmsi`` / ``hour_ts`` rows, in the same order.
    """
    rng = np.random.default_rng(seed)
    matrices, keys = [], []
    for day in _days(split):
        table = read_day(ctx, zone, day, model_columns(names))
        if table is None or table.num_rows == 0:
            continue
        table = _sample(table, zone.max_rows_per_day, rng)
        matrices.append(features.to_matrix(table, names))
        keys.append(table.select(["mmsi", "hour_ts"]))
    if not matrices:
        return np.zeros((0, len(names))), features.VESSEL_HOUR_SCHEMA.empty_table().select(
            ["mmsi", "hour_ts"]
        )
    return np.concatenate(matrices), pa.concat_tables(keys)


def fingerprint(table: pa.Table) -> str:
    """Short hash of the training rows' keys (identifies the exact training set)."""
    digest = hashlib.sha256()
    for mmsi, hour in zip(table["mmsi"].to_pylist(), table["hour_ts"].to_pylist(), strict=True):
        digest.update(f"{mmsi}|{hour.isoformat()}".encode())
    return digest.hexdigest()[:16]


def _libraries() -> dict[str, str]:
    versions = {}
    for name in ("scikit-learn", "shap", "torch", "numpy", "pyarrow"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            continue
    return versions


def _training_info(zone: ZoneConfig, train: pa.Table) -> dict[str, Any]:
    """Periods, row count and fingerprint of the training rows (``mmsi`` / ``hour_ts``)."""
    return {
        "source": zone.source,
        "train": [zone.train.start.isoformat(), zone.train.end.isoformat()],
        "validation": [zone.validation.start.isoformat(), zone.validation.end.isoformat()],
        "test": [zone.test.start.isoformat(), zone.test.end.isoformat()],
        "rows": train.num_rows,
        "fingerprint": fingerprint(train),
    }


def train_iforest(
    ctx: Context, zone: ZoneConfig, version: str, with_weather: bool = False, seed: int = 0,
    grid: list[dict[str, Any]] | None = None,
) -> registry.ArtifactMetadata:  # fmt: skip
    """Train the Isolation Forest of a zone and store it as ``version``.

    The forest learns the vessel behaviour (AIS features): with the weather as inputs it
    isolates storms rather than vessels. The rough-weather thresholds of the training period are
    stored with it, to mark the alerts that a manoeuvre in rough weather explains.

    Args:
        ctx: Run context (store).
        zone: Zone configuration (periods, sampling, threshold quantile).
        version: New version name (must not exist).
        with_weather: Also give it the weather features as inputs (comparison only).
        seed: Sampling and model seed.
        grid: Configurations to try (default ``iforest.DEFAULT_GRID``; one configuration, e.g.
            the one ``evaluate-models`` chose, to train it alone).

    Returns:
        The stored metadata.

    Raises:
        ValueError: If a period has no rows (days not processed yet).
    """
    names = feature_names(with_weather)
    x: dict[str, np.ndarray] = {}
    training: dict[str, Any] = {}
    cleaned: dict[str, Any] = {}
    for name in ("train", "validation", "test"):
        x[name], keys = load_matrix(ctx, zone, getattr(zone, name), seed, names)
        if len(x[name]) == 0 and name != "test":
            raise ValueError(f"{zone.zone_id}: no vessel-hour rows in the {name} period")
        if name == "train":
            keep = cleaning.keep_for_training(x[name], names)
            cleaned = cleaning.summary(len(keep), int(keep.sum()))
            x[name], keys = x[name][keep], keys.filter(pa.array(keep))
            training = _training_info(zone, keys)
        x[name] = cleaning.correct(x[name], names)
    trained = iforest.train(x["train"], x["validation"], x["test"], zone.alert_quantile, grid)
    sample = x["validation"][: min(2000, len(x["validation"]))]
    trained.metrics["shap_global"] = iforest.global_importance(trained.pipeline, sample, names)
    trained.metrics["cleaning"] = cleaned
    reference = x["validation"][:REFERENCE_ROWS]
    metadata = registry.ArtifactMetadata(
        model=iforest.MODEL_NAME,
        version=version,
        zone_id=zone.zone_id,
        model_file="model.joblib",
        feature_names=names,
        feature_set_version=features.FEATURE_SET_VERSION,
        threshold=trained.threshold,
        params={
            **trained.params,
            "cleaning": cleaning.CLEANING_VERSION,
            "seed": seed,
            "with_weather": with_weather,
            **_weather_params(ctx, zone, seed),
        },
        training=training,
        metrics=trained.metrics,
        reference_inputs=[[None if np.isnan(v) else float(v) for v in row] for row in reference],
        reference_outputs=[float(v) for v in iforest.anomaly_score(trained.pipeline, reference)],
        libraries=_libraries(),
    )
    content = iforest.dumps(trained.pipeline)
    registry.save(ctx.filesystem, ctx.root, metadata, content)
    tracking.log_version(metadata, content)
    return metadata


def _weather_params(ctx: Context, zone: ZoneConfig, seed: int) -> dict[str, Any]:
    """Rough-weather thresholds of the training period, stored with a model version."""
    # Same seed as the training rows, so the same sampled hours.
    severity, _ = load_matrix(ctx, zone, zone.train, seed, weather_context.SEVERITY_FEATURES)
    return {
        "weather_thresholds": weather_context.thresholds(severity),
        "rough_quantile": weather_context.ROUGH_QUANTILE,
    }


def load_windows(
    ctx: Context, zone: ZoneConfig, split: Split, names: list[str], window: int, seed: int
) -> tuple[np.ndarray, np.ndarray]:
    """Sampled windows ending in a period (each day with the previous day as history).

    The window ends are drawn first, among the day's vessel-hours, and only their vessels are
    kept: a day builds a few hundred windows instead of all of them (~50,000, 1 h 30 over the
    history).
    """
    values, masks, _ = load_windows_with_days(ctx, zone, split, names, window, seed)
    return values, masks


def load_windows_with_days(
    ctx: Context, zone: ZoneConfig, split: Split, names: list[str], window: int, seed: int,
    dtype: type = np.float64,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:  # fmt: skip
    """``load_windows``, plus the day each window ends on (to cut periods afterwards).

    ``dtype`` float32 halves the memory of the long comparisons.
    """
    rng = np.random.default_rng(seed)
    values, masks, days = [], [], []
    for day in _days(split):
        today = read_day(ctx, zone, day, model_columns(names))
        if today is None or today.num_rows == 0:
            continue
        if today.num_rows > zone.max_windows_per_day:
            keep = np.sort(rng.choice(today.num_rows, zone.max_windows_per_day, replace=False))
            drawn = today.take(pa.array(keep))
        else:
            drawn = today
        ends = set(zip(drawn["mmsi"].to_pylist(), drawn["hour_ts"].to_pylist(), strict=True))
        before = read_day(ctx, zone, day - timedelta(days=1), model_columns(names))
        both = today if before is None else pa.concat_tables([before, today])
        vessels = pa.array(sorted({mmsi for mmsi, _ in ends}), both.schema.field("mmsi").type)
        both = both.filter(pc.is_in(both["mmsi"], value_set=vessels))
        v, m, _ = sequence.build_windows(both, names, window, ends=ends)
        values.append(v.astype(dtype, copy=False))
        masks.append(m)
        days.append(np.full(len(v), day.toordinal()))
    if not values:
        empty = np.zeros((0, window, len(names)))
        return empty, np.zeros((0, window), np.float32), np.zeros(0, dtype=int)
    return np.concatenate(values), np.concatenate(masks), np.concatenate(days)


def train_sequence(
    ctx: Context, zone: ZoneConfig, version: str, arch: str = "lstm", window: int = 24,
    epochs: int = 30, seed: int = 0, with_weather: bool = False, hidden: int = 32,
    lr: float = 1e-3, noise: float = 0.0,
) -> registry.ArtifactMetadata:  # fmt: skip
    """Train the autoencoder of the AIS behaviour of a zone and store it as ``version``.

    It reconstructs the AIS features only. The weather is not an input by default: the alerts
    are crossed with it afterwards (``weather_context``), with the rough-weather thresholds of
    the training period stored with the version. The weather as an input context (v2) gave a
    higher error than the AIS alone, ``with_weather`` keeps it for comparison. Training stops
    early when the error on the last 10 % of the training days stops improving.

    Args:
        ctx: Run context (store).
        zone: Zone configuration.
        version: New version name.
        arch: "lstm" or "attention".
        window: Window length in hours.
        epochs: Maximum training passes.
        seed: Sampling and model seed.
        with_weather: Also give it the weather features as input context (comparison only).
        hidden: Hidden size.
        lr: Adam learning rate.
        noise: Standard deviation of the Gaussian noise added to the scaled inputs while
            training (denoising autoencoder; 0: none). The target stays the clean window.

    Returns:
        The stored metadata.
    """
    names = feature_names(with_weather)
    train_values, train_masks, train_days = load_windows_with_days(
        ctx, zone, zone.train, names, window, seed
    )
    keep = cleaning.keep_for_training(train_values[:, -1, :], names)
    cleaned = cleaning.summary(len(keep), int(keep.sum()))
    train_values = cleaning.correct(train_values[keep], names)
    train_masks, train_days = train_masks[keep], train_days[keep]
    data = {"train": (train_values, train_masks)}
    for name in ("validation", "test"):
        values, masks = load_windows(ctx, zone, getattr(zone, name), names, window, seed)
        data[name] = (cleaning.correct(values, names), masks)
    if len(train_values) == 0 or len(data["validation"][0]) == 0:
        raise ValueError(f"{zone.zone_id}: no windows in the train or validation period")
    fit, stop = evaluation.early_stopping_split(train_days)
    model = sequence.fit(
        train_values[fit], train_masks[fit], names, arch, hidden=hidden, epochs=epochs,
        seed=seed, targets=features.AIS_FEATURES, lr=lr, noise=noise,
        early_stopping=(train_values[stop], train_masks[stop]),
    )  # fmt: skip
    val = model.score(*data["validation"])
    test = model.score(*data["test"])
    threshold = float(np.quantile(val, zone.alert_quantile))
    metrics = {
        "validation_error_mean": float(np.mean(val)),
        "test_error_mean": float(np.mean(test)) if len(test) else None,
        "test_alert_rate": float(np.mean(test >= threshold)) if len(test) else None,
        "windows": {name: int(len(v[0])) for name, v in data.items()},
        "cleaning": cleaned,
        "note": "no labels: reconstruction errors and alert rates only, no accuracy",
    }
    ref_values, ref_masks = (
        data["validation"][0][:REFERENCE_ROWS],
        data["validation"][1][:REFERENCE_ROWS],
    )
    metadata = registry.ArtifactMetadata(
        model=sequence.MODEL_NAME,
        version=version,
        zone_id=zone.zone_id,
        model_file="model.pt",
        feature_names=names,
        feature_set_version=features.FEATURE_SET_VERSION,
        threshold=threshold,
        params={
            "arch": arch,
            "targets": features.AIS_FEATURES,
            "window": window,
            "hidden": model.hidden,
            "lr": lr,
            "epochs": epochs,
            "epochs_run": model.epochs_run,
            "noise": noise,
            "cleaning": cleaning.CLEANING_VERSION,
            "seed": seed,
            "with_weather": with_weather,
            **_weather_params(ctx, zone, seed),
        },  # fmt: skip
        training={"source": zone.source, "windows": metrics["windows"]},
        metrics=metrics,
        reference_inputs=[
            [None if np.isnan(v) else float(v) for v in step] + [float(mask)]
            for window_values, window_mask in zip(ref_values, ref_masks, strict=True)
            for step, mask in zip(window_values, window_mask, strict=True)
        ],
        reference_outputs=[float(v) for v in model.score(ref_values, ref_masks)],
        libraries=_libraries(),
    )
    content = sequence.dumps(model)
    registry.save(ctx.filesystem, ctx.root, metadata, content)
    tracking.log_version(metadata, content)
    return metadata


def evaluate_models(
    ctx: Context, zone: ZoneConfig, n_folds: int = 4, window: int = 24,
    windows_per_day: int = 200, seed: int = 0,
    search: tuple[evaluation.Candidate, ...] = evaluation.SEARCH_SPACE, clean: bool = True,
) -> dict[str, Any]:  # fmt: skip
    """Tune and compare the model families by temporal cross-validation (``evaluation``).

    Reads the windows of the train and validation periods only (the test stays unseen), with
    the weather (input of the multimodal candidate, rough weather of the others). Fewer windows
    per day than for training keep the ~70 fits to a few hours; the report goes to the store
    next to the versions and to MLflow.

    Args:
        ctx: Run context (store).
        zone: Zone configuration.
        n_folds: Number of temporal folds.
        window: Window length in hours.
        windows_per_day: Windows drawn per day.
        seed: Sampling, injection and model seed.
        search: Configurations to try.
        clean: Apply the cleaning (False: the raw-input baseline, for comparison).

    Returns:
        The report, with each family's best configuration and the choice.
    """
    names = feature_names(True)
    sampled = replace(zone, max_windows_per_day=windows_per_day)
    values, masks, days = load_windows_with_days(
        ctx, sampled, evaluation.evaluation_days(zone), names, window, seed, np.float32
    )
    report = evaluation.evaluate(values, masks, days, names, zone, search, n_folds, seed,
                                 clean=clean)  # fmt: skip
    report.update(zone_id=zone.zone_id, window=window, windows_per_day=windows_per_day,
                  seed=seed, created_at=datetime.now(UTC).isoformat(),
                  cleaning=cleaning.CLEANING_VERSION if clean else None)  # fmt: skip
    registry.save_report(ctx.filesystem, ctx.root, zone.zone_id, "model-selection", report)
    tracking.log_report(zone.zone_id, "model-selection", report)
    return report
