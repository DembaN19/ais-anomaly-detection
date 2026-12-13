"""Training jobs, apart from the daily pipeline: read the Gold vessel-hour partitions of a zone,
split them by period (train < validation < test, no overlap), fit, and store a new version.

The daily pipeline never trains: it scores with the version pinned in its settings.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import logging
from datetime import date, timedelta
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

from services.dma_pipeline.src.ais_dma.io import exists, read_parquet
from services.dma_pipeline.src.ais_dma.layout import vessel_hour_key
from services.dma_pipeline.src.ais_dma.ml import (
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
    """AIS features, plus the weather block when asked (context of the sequence model)."""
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
    ctx: Context, zone: ZoneConfig, version: str, with_weather: bool = False, seed: int = 0
) -> registry.ArtifactMetadata:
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

    Returns:
        The stored metadata.

    Raises:
        ValueError: If a period has no rows (days not processed yet).
    """
    names = feature_names(with_weather)
    x: dict[str, np.ndarray] = {}
    training: dict[str, Any] = {}
    for name in ("train", "validation", "test"):
        x[name], keys = load_matrix(ctx, zone, getattr(zone, name), seed, names)
        if len(x[name]) == 0 and name != "test":
            raise ValueError(f"{zone.zone_id}: no vessel-hour rows in the {name} period")
        if name == "train":
            training = _training_info(zone, keys)
    # Same seed, so the same sampled training rows.
    severity, _ = load_matrix(ctx, zone, zone.train, seed, weather_context.SEVERITY_FEATURES)
    trained = iforest.train(x["train"], x["validation"], x["test"], zone.alert_quantile)
    sample = x["validation"][: min(2000, len(x["validation"]))]
    trained.metrics["shap_global"] = iforest.global_importance(trained.pipeline, sample, names)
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
            "seed": seed,
            "with_weather": with_weather,
            "weather_thresholds": weather_context.thresholds(severity),
            "rough_quantile": weather_context.ROUGH_QUANTILE,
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


def load_windows(
    ctx: Context, zone: ZoneConfig, split: Split, names: list[str], window: int, seed: int
) -> tuple[np.ndarray, np.ndarray]:
    """Sampled windows ending in a period (each day with the previous day as history)."""
    rng = np.random.default_rng(seed)
    values, masks = [], []
    for day in _days(split):
        today = read_day(ctx, zone, day, model_columns(names))
        if today is None or today.num_rows == 0:
            continue
        before = read_day(ctx, zone, day - timedelta(days=1), model_columns(names))
        both = today if before is None else pa.concat_tables([before, today])
        hours = sorted(set(today["hour_ts"].to_pylist()))
        v, m, _ = sequence.build_windows(both, names, window, hours)
        if len(v) > zone.max_windows_per_day:
            keep = np.sort(rng.choice(len(v), zone.max_windows_per_day, replace=False))
            v, m = v[keep], m[keep]
        values.append(v)
        masks.append(m)
    if not values:
        return np.zeros((0, window, len(names))), np.zeros((0, window), np.float32)
    return np.concatenate(values), np.concatenate(masks)


def _fit_and_rate(
    data: dict[str, tuple[np.ndarray, np.ndarray]], loaded: list[str], inputs: list[str],
    arch: str, epochs: int, seed: int, quantile: float,
) -> tuple[sequence.SequenceModel, float, dict[str, Any]]:  # fmt: skip
    """Fit on train (AIS targets), threshold on validation, report on test.

    Args:
        data: Windows and masks per period, columns in ``loaded`` order.
        loaded: Columns of the windows.
        inputs: Columns given to the model (the AIS targets, plus context columns).
        arch: "lstm" or "attention".
        epochs: Training passes.
        seed: Model seed.
        quantile: Validation quantile used as threshold.

    Returns:
        The model, its threshold and its summary (with the test scores).
    """
    idx = [loaded.index(name) for name in inputs]
    model = sequence.fit(data["train"][0][:, :, idx], data["train"][1], inputs, arch,
                         epochs=epochs, seed=seed, targets=features.AIS_FEATURES)  # fmt: skip
    val = model.score(data["validation"][0][:, :, idx], data["validation"][1])
    test = model.score(data["test"][0][:, :, idx], data["test"][1])
    threshold = float(np.quantile(val, quantile)) if len(val) else float("inf")
    summary = {
        "validation_error_mean": float(np.mean(val)) if len(val) else None,
        "test_error_mean": float(np.mean(test)) if len(test) else None,
        "test_alert_rate": float(np.mean(test >= threshold)) if len(test) else None,
    }
    return model, threshold, {"summary": summary, "test_scores": test}


def train_sequence(
    ctx: Context, zone: ZoneConfig, version: str, arch: str = "lstm", window: int = 24,
    epochs: int = 5, seed: int = 0,
) -> registry.ArtifactMetadata:  # fmt: skip
    """Train the autoencoder of the AIS behaviour with the weather as context.

    It is compared with the same model without the weather, on the same windows and the same
    AIS targets: a lower error with the context means the weather explains part of the
    behaviour (``weather_context_error_reduction``).

    Args:
        ctx: Run context (store).
        zone: Zone configuration.
        version: New version name.
        arch: "lstm" or "attention".
        window: Window length in hours.
        epochs: Training passes.
        seed: Sampling and model seed.

    Returns:
        The stored metadata (the model with the weather context; the comparison is in its
        metrics).
    """
    names = feature_names(True)
    data = {name: load_windows(ctx, zone, getattr(zone, name), names, window, seed)
            for name in ("train", "validation", "test")}  # fmt: skip
    if len(data["train"][0]) == 0 or len(data["validation"][0]) == 0:
        raise ValueError(f"{zone.zone_id}: no windows in the train or validation period")
    model, threshold, fused = _fit_and_rate(
        data, names, names, arch, epochs, seed, zone.alert_quantile
    )
    _, ais_threshold, ais_only = _fit_and_rate(
        data, names, feature_names(False), arch, epochs, seed, zone.alert_quantile
    )
    with_context = fused["summary"]["validation_error_mean"]
    without = ais_only["summary"]["validation_error_mean"]
    alerts_fused = fused["test_scores"] >= threshold
    alerts_ais = ais_only["test_scores"] >= ais_threshold
    union = np.sum(alerts_fused | alerts_ais)
    metrics = {
        "ais_weather": fused["summary"],
        "ais_only": ais_only["summary"],
        "test_alert_jaccard": float(np.sum(alerts_fused & alerts_ais) / union) if union else None,
        "weather_context_error_reduction": (1 - with_context / without) if without else None,
        "windows": {name: int(len(v[0])) for name, v in data.items()},
        "note": "no labels: reconstruction errors and alert overlap only, no accuracy",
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
            "epochs": epochs,
            "seed": seed,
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
