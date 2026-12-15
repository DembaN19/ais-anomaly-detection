"""Daily scoring with the pinned model versions (never the latest one implicitly).

Loading a version checks its zone, its feature order and replays its reference prediction:
a wrong, corrupted or incompatible artifact stops the scoring instead of producing scores.
Scores are anomaly indicators of one dimension (cahier §8.4): they are stored next to, never
merged with, the rule-based events and the sanctions matches. An alert of either model led by a
manoeuvre in rough weather is marked ``*_weather_explained`` (``weather_context``): kept, with a
lower priority, never removed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pyarrow as pa

from services.dma_pipeline.src.ais_dma.ml import (
    cleaning,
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
        ("wind_gusts_max", pa.float64()),
        ("wave_height_mean", pa.float64()),
        ("iforest_version", pa.string()),
        ("sequence_score", pa.float64()),
        ("sequence_alert", pa.bool_()),
        ("sequence_top_features", pa.string()),
        ("sequence_weather_explained", pa.bool_()),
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


def load_iforest(
    filesystem: Any,
    root: str,
    zone_id: str,
    version: str,
    expected_sha256: str | None = None,
    require_digest: bool = False,
) -> LoadedModel:
    """Load and check a pinned Isolation Forest version."""
    metadata, content = registry.load(
        filesystem, root, zone_id, iforest.MODEL_NAME, version, expected_sha256, require_digest
    )
    _check(metadata, zone_id)
    pipeline = iforest.loads(content)
    reference = np.array(metadata.reference_inputs, dtype=np.float64).reshape(
        -1, len(metadata.feature_names)
    )
    outputs = list(iforest.anomaly_score(pipeline, reference)) if len(reference) else []
    registry.check_reference(metadata, outputs, REFERENCE_TOLERANCE)
    return LoadedModel(metadata, pipeline)


def load_sequence(
    filesystem: Any,
    root: str,
    zone_id: str,
    version: str,
    expected_sha256: str | None = None,
    require_digest: bool = False,
) -> LoadedModel:
    """Load and check a pinned sequence autoencoder version."""
    metadata, content = registry.load(
        filesystem, root, zone_id, sequence.MODEL_NAME, version, expected_sha256, require_digest
    )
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
    if cleaning.applies(model.metadata.params):
        x = cleaning.correct(x, names)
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
    columns.update(_weather_columns(model, today, "iforest", alerts, explanations))
    return columns


def _weather_columns(
    model: LoadedModel,
    today: pa.Table,
    prefix: str,
    alerts: np.ndarray,
    explanations: list[str | None],
) -> dict[str, list]:
    """Rough weather of each hour and the alerts it explains (versions with thresholds only)."""
    limits = model.metadata.params.get("weather_thresholds")
    if not limits:  # versions trained before the weather context have no thresholds
        return {}
    rough = weather_context.rough(today, limits)
    return {
        "rough_weather": rough.tolist(),
        f"{prefix}_weather_explained": weather_context.explained(alerts, explanations, rough),
    }


def _sequence_columns(
    model: LoadedModel, today: pa.Table, previous: pa.Table | None
) -> dict[str, list]:
    """Score of each (mmsi, hour) of the day from its window ending at that hour.

    Alerts are explained by the features their last hour reconstructs worst, then crossed with
    the weather of that hour.
    """
    window = model.metadata.params["window"]
    history = today if previous is None else pa.concat_tables([previous, today])
    hours: list[datetime] = sorted(set(today["hour_ts"].to_pylist()))
    values, masks, keys = sequence.build_windows(
        history, model.metadata.feature_names, window, hours
    )
    if cleaning.applies(model.metadata.params):
        values = cleaning.correct(values, model.metadata.feature_names)
    window_scores = model.model.score(values, masks)
    threshold = model.metadata.threshold
    flagged = np.flatnonzero(window_scores >= threshold)
    texts = model.model.explain(values[flagged], masks[flagged]) if len(flagged) else []
    position = {key: k for k, key in enumerate(keys)}
    explained_by = {keys[k]: text for k, text in zip(flagged, texts, strict=True)}
    pairs = list(zip(today["mmsi"].to_pylist(), today["hour_ts"].to_pylist(), strict=True))
    scores = [
        float(window_scores[position[p]]) if p in position else None for p in pairs
    ]  # fmt: skip
    alerts = [None if s is None else bool(s >= threshold) for s in scores]
    explanations = [explained_by.get(p) for p in pairs]
    columns = {
        "sequence_score": scores,
        "sequence_alert": alerts,
        "sequence_top_features": explanations,
        "sequence_version": [model.metadata.version] * today.num_rows,
    }
    as_bool = np.array([bool(a) for a in alerts], dtype=bool)
    columns.update(_weather_columns(model, today, "sequence", as_bool, explanations))
    return columns


# Hourly weather copied into the scores, so the vessel summary can show what the ship met.
WEATHER_SHOWN = ("wind_gusts_max", "wave_height_mean")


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
    for name in WEATHER_SHOWN:  # the weather the analyst sees next to the alerts
        if name in today.column_names:
            columns[name] = today[name].to_pylist()
    if forest is not None:
        columns.update(_iforest_columns(forest, today))
    if seq is not None:
        seq_columns = _sequence_columns(seq, today, previous)
        if "rough_weather" in columns:  # the forest's, from the same training quantile
            seq_columns.pop("rough_weather", None)
        columns.update(seq_columns)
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
        ("sequence_top_features", pa.string()),
        ("sequence_weather_explained_hours", pa.int64()),
        ("rough_weather_hours", pa.int64()),
        ("wind_gusts_max_ms", pa.float64()),
        ("wave_height_max_m", pa.float64()),
        ("iforest_version", pa.string()),
        ("sequence_version", pa.string()),
    ]
)


# Columns added to the score files over time: older files read them as null.
_LATER_SCORE_COLUMNS = (
    ("rough_weather", pa.bool_()),
    ("wind_gusts_max", pa.float64()),
    ("wave_height_mean", pa.float64()),
    ("sequence_top_features", pa.string()),
    ("sequence_weather_explained", pa.bool_()),
)


def _new_summary(row: dict) -> dict:
    """Empty per-vessel summary of a day, before its first hour."""
    return {
        "mmsi": row["mmsi"], "zone_id": row["zone_id"], "iforest_max_score": None,
        "iforest_alert_hours": 0, "iforest_top_features": None,
        "iforest_weather_explained_hours": 0, "sequence_max_score": None,
        "sequence_alert_hours": 0, "sequence_top_features": None,
        "sequence_weather_explained_hours": 0, "rough_weather_hours": None,
        "wind_gusts_max_ms": None, "wave_height_max_m": None,
        "iforest_version": row["iforest_version"], "sequence_version": row["sequence_version"],
    }  # fmt: skip


def _higher(value: float | None, best: float | None) -> bool:
    """Whether ``value`` beats the best so far (None never beats, anything beats None)."""
    return value is not None and (best is None or value > best)


def _add_hour(summary: dict, row: dict) -> None:
    """Fold one scored hour into the vessel's daily summary."""
    if _higher(row["iforest_score"], summary["iforest_max_score"]):
        summary["iforest_max_score"] = row["iforest_score"]
        summary["iforest_top_features"] = row["iforest_top_features"]
    if _higher(row["sequence_score"], summary["sequence_max_score"]):
        summary["sequence_max_score"] = row["sequence_score"]
        summary["sequence_top_features"] = row["sequence_top_features"]
    for model in ("iforest", "sequence"):
        summary[f"{model}_alert_hours"] += int(bool(row[f"{model}_alert"]))
        summary[f"{model}_weather_explained_hours"] += int(bool(row[f"{model}_weather_explained"]))
    if row["rough_weather"] is not None:  # unknown stays None, not zero
        summary["rough_weather_hours"] = (summary["rough_weather_hours"] or 0) + int(
            row["rough_weather"]
        )
    for source, target in (("wind_gusts_max", "wind_gusts_max_ms"),
                           ("wave_height_mean", "wave_height_max_m")):  # fmt: skip
        if _higher(row[source], summary[target]):
            summary[target] = row[source]


def vessel_day_scores(scores: pa.Table) -> pa.Table:
    """Per-vessel daily summary: worst hour of each model and its explanation, alert hours
    (and those the weather explains), rough-weather hours and the worst gusts and waves met.

    Args:
        scores: Hourly scores of one day (SCORE_SCHEMA, or an older subset of it).

    Returns:
        One row per vessel with VESSEL_SCORE_SCHEMA, sorted by MMSI.
    """
    for name, field in _LATER_SCORE_COLUMNS:
        if name not in scores.column_names:
            scores = scores.append_column(name, pa.nulls(scores.num_rows, field))
    best: dict[int, dict] = {}
    for row in scores.to_pylist():
        _add_hour(best.setdefault(row["mmsi"], _new_summary(row)), row)
    return pa.Table.from_pylist([best[m] for m in sorted(best)], schema=VESSEL_SCORE_SCHEMA)
