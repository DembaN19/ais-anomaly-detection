"""Weather as the context of a behaviour, never as an anomaly by itself.

A course or speed change in rough weather may be a legitimate avoidance of the weather: the
anomaly models learn the vessel behaviour on the AIS features only, and their alerts are crossed
with the weather afterwards: an alert led by a manoeuvre (its first explaining feature: SHAP for
the Isolation Forest, worst reconstructed feature for the sequence model) in rough weather is
marked as explicable by the weather. It is kept and
shown, as a separate dimension, never deleted.

Rough weather is relative to the zone: an hour is rough when one of its weather values reaches
the ``ROUGH_QUANTILE`` of the training period (thresholds stored with the model version).
"""

from __future__ import annotations

import json

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc

SEVERITY_FEATURES = ["wind_speed_mean", "wind_gusts_max", "wave_height_mean", "swell_height_mean"]
MANOEUVRE_FEATURES = frozenset(
    {
        "sog_mean",
        "sog_std",
        "sog_max",
        "course_change_rate_mean",
        "course_change_max_deg",
        "heading_cog_diff_mean",
        "rot_abs_mean",
    }
)
ROUGH_QUANTILE = 0.95


def thresholds(x: np.ndarray, quantile: float = ROUGH_QUANTILE) -> dict[str, float]:
    """Rough-weather threshold of each severity feature on training rows.

    Args:
        x: Training rows, columns in ``SEVERITY_FEATURES`` order (NaN allowed).
        quantile: Share of training hours below the threshold.

    Returns:
        Threshold per feature (features without any value are left out).
    """
    result = {}
    for k, name in enumerate(SEVERITY_FEATURES):
        column = x[:, k]
        if np.isfinite(column).any():
            result[name] = float(np.nanquantile(column, quantile))
    return result


def rough(table: pa.Table, limits: dict[str, float]) -> np.ndarray:
    """Hours whose weather reaches a threshold on at least one severity feature.

    Args:
        table: Vessel-hour rows with the weather columns.
        limits: Output of ``thresholds``.

    Returns:
        A boolean array (missing weather is not rough).
    """
    mask = np.zeros(table.num_rows, dtype=bool)
    for name, limit in limits.items():
        if name in table.column_names:
            values = pc.fill_null(pc.cast(table[name], pa.float64()), np.nan).to_numpy()
            mask |= np.nan_to_num(values, nan=-np.inf) >= limit
    return mask


def leading_feature(explanation: str | None) -> str | None:
    """First feature of an alert explanation (JSON list, the strongest first)."""
    if not explanation:
        return None
    items = json.loads(explanation)
    return items[0]["feature"] if items else None


def explained(
    alerts: np.ndarray, explanations: list[str | None], rough_hours: np.ndarray
) -> list[bool | None]:
    """Alerts led by a manoeuvre (course or speed) in rough weather.

    Args:
        alerts: Alert of each row.
        explanations: SHAP explanation of each row (None when not an alert).
        rough_hours: Output of ``rough`` for the same rows.

    Returns:
        True / False for each alert, None for the rows that are not alerts.
    """
    result: list[bool | None] = []
    for alert, text, is_rough in zip(alerts, explanations, rough_hours, strict=True):
        if not alert:
            result.append(None)
        else:
            result.append(bool(is_rough) and leading_feature(text) in MANOEUVRE_FEATURES)
    return result
