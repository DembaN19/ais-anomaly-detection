"""Daily scoring with the pinned model versions (never the latest one implicitly).

Loading a version checks its zone, its feature order and replays its reference prediction:
a wrong, corrupted or incompatible artifact stops the scoring instead of producing scores.
Scores are anomaly indicators of one dimension (cahier §8.4): they are stored next to, never
merged with, the rule-based events and the sanctions matches. An Isolation Forest alert led by a
manoeuvre in rough weather is marked ``iforest_weather_explained`` (``weather_context``): kept,
with a lower priority, never removed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pyarrow as pa

from services.dma_pipeline.src.ais_dma.ml import (
    features,
    iforest,
    registry,
    sequence,
    weather_context,
)

REFERENCE_TOLERANCE = 1e-6
_UTC = pa.timestamp("us", tz="UTC")

SCORE_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("hour_ts", _UTC),
        ("zone_id", pa.string()),
        ("iforest_score", pa.float64()),
        ("iforest_alert", pa.bool_()),
        ("iforest_top_features", pa.string()),
        ("iforest_weather_explained", pa.bool_()),
        ("rough_weather", pa.bool_()),
        ("iforest_version", pa.string()),
        ("sequence_score", pa.float64()),
        ("sequence_alert", pa.bool_()),
        ("sequence_version", pa.string()),
    ]
)


def _check(metadata: registry.ArtifactMetadata, zone_id: str) -> None:
    """Zone, feature set and columns of a version against what the pipeline produces."""
    columns = [field.name for field in features.VESSEL_HOUR_SCHEMA]
    registry.check_compatible(metadata, zone_id, features.FEATURE_SET_VERSION, columns)


@dataclass
class LoadedModel:
    """A checked model version ready to score."""

    metadata: registry.ArtifactMetadata
    model: Any


def load_iforest(filesystem: Any, root: str, zone_id: str, version: str) -> LoadedModel:
    """Load and check a pinned Isolation Forest version."""
    metadata, content = registry.load(filesystem, root, zone_id, iforest.MODEL_NAME, version)
    _check(metadata, zone_id)
    pipeline = iforest.loads(content)
    reference = np.array(metadata.reference_inputs, dtype=np.float64).reshape(
        -1, len(metadata.feature_names)
    )
    outputs = list(iforest.anomaly_score(pipeline, reference)) if len(reference) else []
    registry.check_reference(metadata, outputs, REFERENCE_TOLERANCE)
    return LoadedModel(metadata, pipeline)


def load_sequence(filesystem: Any, root: str, zone_id: str, version: str) -> LoadedModel:
    """Load and check a pinned sequence autoencoder version."""
    metadata, content = registry.load(filesystem, root, zone_id, sequence.MODEL_NAME, version)
    _check(metadata, zone_id)
    params = metadata.params
    model = sequence.loads(
        content,
        params["arch"],
        metadata.feature_names,
        params["window"],
        params["hidden"],
        params.get("targets"),
    )
    width = len(metadata.feature_names)
    steps = np.array(metadata.reference_inputs, dtype=np.float64).reshape(
        -1, params["window"], width + 1
    )
    outputs = list(model.score(steps[:, :, :width], steps[:, :, width].astype(np.float32)))
    registry.check_reference(metadata, outputs, 1e-4)
    return LoadedModel(metadata, model)


def _iforest_columns(model: LoadedModel, today: pa.Table) -> dict[str, list]:
    """Scores, alerts and SHAP explanations (alerts only) of the day's rows."""
    names = model.metadata.feature_names
    x = features.to_matrix(today, names)
    scores = iforest.anomaly_score(model.model, x) if len(x) else np.zeros(0)
    alerts = scores >= model.metadata.threshold
    explanations: list[str | None] = [None] * len(x)
    if alerts.any():
        explained = iforest.explain(model.model, x[alerts], names)
        for position, text in zip(np.flatnonzero(alerts), explained, strict=True):
            explanations[position] = text
    columns = {
        "iforest_score": scores.tolist(),
        "iforest_alert": alerts.tolist(),
        "iforest_top_features": explanations,
        "iforest_version": [model.metadata.version] * len(x),
    }
    limits = model.metadata.params.get("weather_thresholds")
    if limits:  # versions trained before the weather context have no thresholds
        rough = weather_context.rough(today, limits)
        columns["rough_weather"] = rough.tolist()
        columns["iforest_weather_explained"] = weather_context.explained(
            alerts, explanations, rough
        )
    return columns


def _sequence_columns(
    model: LoadedModel, today: pa.Table, previous: pa.Table | None
) -> dict[str, list]:
    """Score of each (mmsi, hour) of the day from its window ending at that hour."""
    window = model.metadata.params["window"]
    history = today if previous is None else pa.concat_tables([previous, today])
    hours: list[datetime] = sorted(set(today["hour_ts"].to_pylist()))
    values, masks, keys = sequence.build_windows(
        history, model.metadata.feature_names, window, hours
    )
    by_key = dict(zip(keys, model.model.score(values, masks).tolist(), strict=True))
    pairs = zip(today["mmsi"].to_pylist(), today["hour_ts"].to_pylist(), strict=True)
    scores = [by_key.get(pair) for pair in pairs]
    threshold = model.metadata.threshold
    return {
        "sequence_score": scores,
        "sequence_alert": [None if s is None else s >= threshold for s in scores],
        "sequence_version": [model.metadata.version] * today.num_rows,
    }


def score_day(
    zone_id: str,
    today: pa.Table,
    previous: pa.Table | None,
    forest: LoadedModel | None,
    seq: LoadedModel | None,
) -> pa.Table:
    """Scores of every vessel-hour of a day.

    Args:
        zone_id: Zone of the models.
        today: Vessel-hour rows of the day.
        previous: Vessel-hour rows of the previous day (history of the windows), or None.
        forest: Pinned Isolation Forest, or None.
        seq: Pinned sequence model, or None.

    Returns:
        A table with SCORE_SCHEMA (columns of an absent model are null).
    """
    n = today.num_rows
    columns: dict[str, Any] = {
        "mmsi": today["mmsi"],
        "hour_ts": today["hour_ts"],
        "zone_id": [zone_id] * n,
    }
    if forest is not None:
        columns.update(_iforest_columns(forest, today))
    if seq is not None:
        columns.update(_sequence_columns(seq, today, previous))
    arrays = [
        pa.array(columns[f.name], f.type) if f.name in columns else pa.nulls(n, f.type)
        for f in SCORE_SCHEMA
    ]
    return pa.Table.from_arrays(arrays, schema=SCORE_SCHEMA)


VESSEL_SCORE_SCHEMA = pa.schema(
    [
        ("mmsi", pa.int64()),
        ("zone_id", pa.string()),
        ("iforest_max_score", pa.float64()),
        ("iforest_alert_hours", pa.int64()),
        ("iforest_top_features", pa.string()),
        ("iforest_weather_explained_hours", pa.int64()),
        ("sequence_max_score", pa.float64()),
        ("sequence_alert_hours", pa.int64()),
        ("iforest_version", pa.string()),
        ("sequence_version", pa.string()),
    ]
)


def vessel_day_scores(scores: pa.Table) -> pa.Table:
    """Per-vessel daily summary: worst hour, alert hours (and those the weather explains)."""
    best: dict[int, dict] = {}
    for row in scores.to_pylist():
        summary = best.setdefault(row["mmsi"], {
            "mmsi": row["mmsi"], "zone_id": row["zone_id"], "iforest_max_score": None,
            "iforest_alert_hours": 0, "iforest_top_features": None,
            "iforest_weather_explained_hours": 0, "sequence_max_score": None,
            "sequence_alert_hours": 0, "iforest_version": row["iforest_version"],
            "sequence_version": row["sequence_version"],
        })  # fmt: skip
        score = row["iforest_score"]
        if score is not None and (summary["iforest_max_score"] is None
                                  or score > summary["iforest_max_score"]):  # fmt: skip
            summary["iforest_max_score"] = score
            summary["iforest_top_features"] = row["iforest_top_features"]
        seq = row["sequence_score"]
        if seq is not None and (summary["sequence_max_score"] is None
                                or seq > summary["sequence_max_score"]):  # fmt: skip
            summary["sequence_max_score"] = seq
        summary["iforest_alert_hours"] += int(bool(row["iforest_alert"]))
        summary["iforest_weather_explained_hours"] += int(bool(row["iforest_weather_explained"]))
        summary["sequence_alert_hours"] += int(bool(row["sequence_alert"]))
    return pa.Table.from_pylist([best[m] for m in sorted(best)], schema=VESSEL_SCORE_SCHEMA)
