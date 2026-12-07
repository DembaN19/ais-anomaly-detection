"""Isolation Forest baseline on vessel-hour features (cahier §8.1).

No ground truth exists (no labelled shadow-fleet behaviour in the data), so nothing here is an
accuracy. A configuration is chosen for its **stability** (rank agreement of the validation
scores between two random seeds), the alert threshold is a quantile of the validation scores,
and the test period only reports what the threshold gives on unseen days (alert rate, score
distribution). ``anomaly_score`` is the opposite of scikit-learn's ``score_samples``: higher
means more isolated, i.e. more unusual, which is not the same as suspicious.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from typing import Any

import numpy as np

MODEL_NAME = "iforest"
DEFAULT_GRID: list[dict[str, Any]] = [
    {"n_estimators": 200, "max_samples": 256, "max_features": 1.0},
    {"n_estimators": 200, "max_samples": 1024, "max_features": 1.0},
    {"n_estimators": 300, "max_samples": 512, "max_features": 0.7},
]


@dataclass
class TrainedForest:
    """A fitted pipeline and what was learnt about it."""

    pipeline: Any
    params: dict[str, Any]
    threshold: float
    metrics: dict[str, Any]


def build_pipeline(params: dict[str, Any], seed: int) -> Any:
    """Median imputation, robust scaling, then Isolation Forest.

    Args:
        params: IsolationForest parameters.
        seed: Random seed.

    Returns:
        An unfitted scikit-learn pipeline.
    """
    from sklearn.ensemble import IsolationForest
    from sklearn.impute import SimpleImputer
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import RobustScaler

    return Pipeline(
        [
            ("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
            ("scale", RobustScaler()),
            ("forest", IsolationForest(random_state=seed, n_jobs=-1, **params)),
        ]
    )


def anomaly_score(pipeline: Any, x: np.ndarray) -> np.ndarray:
    """Higher is more anomalous (opposite of ``score_samples``)."""
    return -pipeline.score_samples(x)


def _spearman(a: np.ndarray, b: np.ndarray) -> float:
    """Rank correlation (no SciPy needed)."""
    ranks_a = np.argsort(np.argsort(a))
    ranks_b = np.argsort(np.argsort(b))
    if len(a) < 2:
        return 1.0
    return float(np.corrcoef(ranks_a, ranks_b)[0, 1])


def _summary(scores: np.ndarray, threshold: float) -> dict[str, float]:
    """Distribution of scores and alert rate at the threshold."""
    if len(scores) == 0:
        return {"n": 0}
    return {
        "n": int(len(scores)),
        "alert_rate": float(np.mean(scores >= threshold)),
        "score_p50": float(np.quantile(scores, 0.5)),
        "score_p99": float(np.quantile(scores, 0.99)),
        "score_max": float(np.max(scores)),
    }


def train(
    x_train: np.ndarray,
    x_val: np.ndarray,
    x_test: np.ndarray,
    alert_quantile: float,
    grid: list[dict[str, Any]] | None = None,
    seeds: tuple[int, int] = (0, 1),
) -> TrainedForest:
    """Fit each configuration with two seeds, keep the most stable, calibrate the threshold.

    Args:
        x_train: Training rows (features in a fixed order, NaN allowed).
        x_val: Validation rows (threshold, stability).
        x_test: Test rows (report only).
        alert_quantile: Validation quantile used as threshold (e.g. 0.99 -> 1 % alerts).
        grid: Configurations to compare (default DEFAULT_GRID).
        seeds: The two seeds compared for stability.

    Returns:
        The chosen pipeline (first seed), its parameters, threshold and metrics.
    """
    candidates = []
    for params in grid or DEFAULT_GRID:
        fitted = {}
        for seed in seeds:
            capped = {**params, "max_samples": min(params["max_samples"], len(x_train))}
            fitted[seed] = build_pipeline(capped, seed).fit(x_train)
        val_scores = {seed: anomaly_score(p, x_val) for seed, p in fitted.items()}
        stability = _spearman(val_scores[seeds[0]], val_scores[seeds[1]])
        candidates.append((stability, params, fitted[seeds[0]], val_scores[seeds[0]]))
    stability, params, pipeline, val_scores = max(candidates, key=lambda c: c[0])
    threshold = float(np.quantile(val_scores, alert_quantile))
    metrics = {
        "stability_spearman_val": stability,
        "grid": [{"params": c[1], "stability": c[0]} for c in candidates],
        "validation": _summary(val_scores, threshold),
        "test": _summary(anomaly_score(pipeline, x_test), threshold),
        "train_rows": int(len(x_train)),
        "note": "no labels: stability and alert rates only, no accuracy",
    }
    return TrainedForest(pipeline, params, threshold, metrics)


def dumps(pipeline: Any) -> bytes:
    """Serialise a fitted pipeline with joblib."""
    import joblib

    buffer = io.BytesIO()
    joblib.dump(pipeline, buffer)
    return buffer.getvalue()


def loads(content: bytes) -> Any:
    """Inverse of ``dumps`` (only for artifacts written by this pipeline)."""
    import joblib

    return joblib.load(io.BytesIO(content))


def explain(pipeline: Any, x: np.ndarray, feature_names: list[str], top: int = 3) -> list[str]:
    """Local SHAP explanation of each row: the features that pushed it towards anomaly.

    TreeExplainer explains the forest's output (average path length) on the scaled features;
    a short path means isolated, so the contribution *towards anomaly* is minus the SHAP
    value. Raw feature values are reported next to their contribution.

    Args:
        pipeline: Fitted pipeline.
        x: Rows to explain (unscaled, same feature order).
        feature_names: Names of the columns of ``x``.
        top: Number of features kept per row.

    Returns:
        One JSON string per row: ``[{"feature", "value", "contribution"}, ...]``.
    """
    contributions = shap_contributions(pipeline, x)
    explanations = []
    for row, values in zip(contributions, x, strict=True):
        order = np.argsort(-row)[:top]
        explanations.append(
            json.dumps(
                [
                    {
                        "feature": feature_names[i],
                        "value": None if np.isnan(values[i]) else round(float(values[i]), 4),
                        "contribution": round(float(row[i]), 4),
                    }
                    for i in order
                ]
            )
        )
    return explanations


def shap_contributions(pipeline: Any, x: np.ndarray) -> np.ndarray:
    """SHAP contributions towards anomaly (one column per feature)."""
    import shap

    transformed = pipeline[:-1].transform(x)
    explainer = shap.TreeExplainer(pipeline[-1])
    return -np.asarray(explainer.shap_values(transformed))


def global_importance(pipeline: Any, x: np.ndarray, feature_names: list[str]) -> dict[str, float]:
    """Mean absolute SHAP contribution of each feature on a sample (global explanation)."""
    contributions = shap_contributions(pipeline, x)
    means = np.mean(np.abs(contributions), axis=0)
    return {name: float(value) for name, value in sorted(
        zip(feature_names, means, strict=True), key=lambda item: -item[1]
    )}  # fmt: skip
