"""Model selection without labels: temporal cross-validation on injected anomalies.

No vessel-hour is labelled, so no model can be scored on real anomalies. Candidates (the
Isolation Forest, the LSTM and the attention autoencoders) are compared on the same windows by
the three usual proxies of unsupervised anomaly detection:

1. **Injected anomalies**: known AIS anomalies are written into the last hour of held-out
   windows (speed spike, position jump, AIS gap, abrupt manoeuvre, and a stop in the middle of a
   passage, which is normal for an hour alone and only anomalous given the hours before). Each
   model scores clean and injected windows: ROC AUC, average precision and the recall at a 1 %
   false-alarm rate, per type and on average.
2. **Temporal cross-validation** (expanding window): each fold trains on the days before a
   block and evaluates on the block, never on the past; the mean and the spread over the folds
   tell how much a difference between two models is worth.
3. **Seed stability**: the last fold is fitted again with another seed; the rank correlation of
   the scores and the overlap of the 1 % top alerts say whether the alerts depend on chance.

Choice (``choose``): the stable candidates (Spearman >= ``MIN_STABILITY``) whose mean average
precision is within one standard error of the best one; among them the simplest (Isolation
Forest, then LSTM, then attention). The test period is never used here: it only reports the
chosen model (``train-*`` commands).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import numpy as np

from services.dma_pipeline.src.ais_dma.ml import features, iforest, sequence
from services.dma_pipeline.src.ais_dma.ml.zones import Split, ZoneConfig

logger = logging.getLogger(__name__)

ANOMALY_TYPES = ("speed_spike", "position_jump", "ais_gap", "abrupt_manoeuvre", "sudden_stop")
INJECTION_QUANTILE = 0.995  # injected values: as high as the top 0.5 % of the training hours
INJECTED_SHARE = 0.1  # injected windows per clean window of an evaluation block
FALSE_ALARM_RATE = 0.01
MIN_STABILITY = 0.8
MOVING_KNOTS = 8.0  # a window "under way" before a sudden stop
SIMPLICITY = ("iforest", "lstm", "attention")


@dataclass(frozen=True)
class Candidate:
    """A model configuration to compare."""

    name: str
    kind: str  # "iforest", "lstm" or "attention"
    params: dict[str, Any] = field(default_factory=dict)


DEFAULT_CANDIDATES = (
    Candidate("iforest", "iforest", {"n_estimators": 300, "max_samples": 512, "max_features": 0.7}),
    Candidate("lstm", "lstm", {"hidden": 32, "epochs": 5}),
    Candidate("attention", "attention", {"hidden": 32, "epochs": 5}),
)


def folds(zone: ZoneConfig, n_folds: int = 4) -> list[tuple[Split, Split]]:
    """Expanding-window folds over the train and validation periods (the test is left out).

    The first half of the span is always trained on; the second half is cut into ``n_folds``
    consecutive blocks, each evaluated by a model trained on every day before it.

    Args:
        zone: Zone configuration.
        n_folds: Number of evaluation blocks.

    Returns:
        (training period, evaluation block) of each fold, in time order.
    """
    start, end = zone.train.start, zone.validation.end
    span = (end - start).days + 1
    first_eval = start + timedelta(days=span // 2)
    block = (end - first_eval).days + 1
    result = []
    for k in range(n_folds):
        eval_start = first_eval + timedelta(days=k * block // n_folds)
        eval_end = first_eval + timedelta(days=(k + 1) * block // n_folds - 1)
        result.append((Split(start, eval_start - timedelta(days=1)), Split(eval_start, eval_end)))
    return result


def _column(names: list[str], name: str) -> int:
    """Position of a feature in the windows."""
    return names.index(name)


def inject(
    values: np.ndarray, names: list[str], kind: str, high: dict[str, float]
) -> tuple[np.ndarray, np.ndarray]:
    """Write one anomaly type into the last hour of copies of the windows.

    Args:
        values: Clean windows (n, window, f), raw values.
        names: Feature order of the windows.
        kind: One of ``ANOMALY_TYPES``.
        high: ``INJECTION_QUANTILE`` of each feature on the training hours.

    Returns:
        The injected windows, and the indexes of the clean windows they come from (a sudden
        stop is only injected into windows under way).
    """
    rows = np.arange(len(values))
    if kind == "sudden_stop":
        sog = values[:, :-1, _column(names, "sog_mean")]
        with np.errstate(invalid="ignore"):
            moving = np.nanmean(sog, axis=1) >= MOVING_KNOTS
        rows = rows[np.nan_to_num(moving, nan=False).astype(bool)]
    out = values[rows].copy()
    last = out[:, -1, :]

    def put(name: str, value: float) -> None:
        last[:, _column(names, name)] = value

    def at_least(name: str, factor: float = 1.0, floor: float = 0.0) -> None:
        # Raised to the rare values of the training hours, never lowered.
        k = _column(names, name)
        last[:, k] = np.fmax(np.nan_to_num(last[:, k]), max(high[name] * factor, floor))

    if kind == "speed_spike":
        for name in ("sog_max", "calc_speed_max", "speed_inconsistency_abs_mean", "sog_std"):
            at_least(name, 1.5)
    elif kind == "position_jump":
        at_least("n_jumps", floor=1.0)
        at_least("calc_speed_max", 3.0)
        at_least("speed_inconsistency_abs_mean", 3.0)
        at_least("distance_m_sum", 2.0)
    elif kind == "ais_gap":
        put("n_obs", 1.0)
        at_least("dt_prev_max_s")
        at_least("n_gaps", floor=1.0)
    elif kind == "abrupt_manoeuvre":
        put("course_change_max_deg", 175.0)
        for name in ("course_change_rate_mean", "rot_abs_mean", "heading_cog_diff_mean"):
            at_least(name, 1.5)
    elif kind == "sudden_stop":
        for name in ("sog_mean", "sog_max", "sog_std"):
            put(name, 0.1)
        put("distance_m_sum", 50.0)
        put("calc_speed_max", 0.2)
    else:
        raise ValueError(f"unknown anomaly type {kind}")
    return out, rows


def _ranks(scores: np.ndarray) -> np.ndarray:
    """Rank of each score (ties in order)."""
    return np.argsort(np.argsort(scores, kind="stable"), kind="stable").astype(np.float64)


def detection(clean: np.ndarray, injected: np.ndarray) -> dict[str, float]:
    """How well injected windows stand out from the clean ones of the same block.

    Args:
        clean: Scores of the clean windows.
        injected: Scores of the injected windows.

    Returns:
        ROC AUC, average precision, and the recall at ``FALSE_ALARM_RATE`` of the clean
        windows (the threshold that alerts on 1 % of normal traffic).
    """
    from sklearn.metrics import average_precision_score, roc_auc_score

    labels = np.r_[np.zeros(len(clean)), np.ones(len(injected))]
    scores = np.nan_to_num(np.r_[clean, injected], nan=-np.inf, neginf=-1e30)
    threshold = np.quantile(clean, 1 - FALSE_ALARM_RATE)
    return {
        "roc_auc": float(roc_auc_score(labels, scores)),
        "average_precision": float(average_precision_score(labels, scores)),
        "recall_at_1pct": float(np.mean(injected >= threshold)),
    }


def stability(a: np.ndarray, b: np.ndarray) -> dict[str, float]:
    """Agreement of two runs that differ by their seed only (scores of the same windows)."""
    top = max(1, int(round(len(a) * FALSE_ALARM_RATE)))
    alerts_a = set(np.argsort(-a, kind="stable")[:top])
    alerts_b = set(np.argsort(-b, kind="stable")[:top])
    rank_a, rank_b = _ranks(a), _ranks(b)
    return {
        "spearman": float(np.corrcoef(rank_a, rank_b)[0, 1]) if len(a) > 1 else 1.0,
        "top_alert_jaccard": len(alerts_a & alerts_b) / len(alerts_a | alerts_b),
    }


class _Scorer:
    """A fitted candidate that scores windows (the forest scores their last hour)."""

    def __init__(self, candidate: Candidate, names: list[str]) -> None:
        """Unfitted scorer of a candidate for windows with the ``names`` features."""
        self.candidate = candidate
        self.names = names
        self.model: Any = None

    def fit(self, values: np.ndarray, masks: np.ndarray, seed: int) -> _Scorer:
        """Fit on training windows (the forest on their last hour); returns itself."""
        params = self.candidate.params
        if self.candidate.kind == "iforest":
            rows = values[:, -1, :]
            capped = {**params, "max_samples": min(params["max_samples"], len(rows))}
            self.model = iforest.build_pipeline(capped, seed).fit(rows)
        else:
            self.model = sequence.fit(
                values, masks, self.names, self.candidate.kind, hidden=params.get("hidden", 32),
                epochs=params.get("epochs", 5), seed=seed, targets=features.AIS_FEATURES,
            )  # fmt: skip
        return self

    def score(self, values: np.ndarray, masks: np.ndarray) -> np.ndarray:
        """Anomaly score of each window (higher is more unusual)."""
        if len(values) == 0:
            return np.zeros(0)
        if self.candidate.kind == "iforest":
            return iforest.anomaly_score(self.model, values[:, -1, :])
        return self.model.score(values, masks)


def _period(days: np.ndarray, split: Split) -> np.ndarray:
    """Windows ending in a period."""
    return (days >= split.start.toordinal()) & (days <= split.end.toordinal())


def evaluate(
    values: np.ndarray,
    masks: np.ndarray,
    days: np.ndarray,
    names: list[str],
    zone: ZoneConfig,
    candidates: tuple[Candidate, ...] = DEFAULT_CANDIDATES,
    n_folds: int = 4,
    seed: int = 0,
) -> dict[str, Any]:
    """Cross-validate every candidate on the same folds and the same injected anomalies.

    Args:
        values: Windows of the train and validation periods (n, window, f), raw values.
        masks: Present hours (n, window).
        days: Day (ordinal) each window ends on.
        names: Feature order (AIS features).
        zone: Zone configuration (periods).
        candidates: Configurations to compare.
        n_folds: Number of temporal folds.
        seed: Seed of the models and of the injected windows.

    Returns:
        Per candidate: per fold and averaged detection, stability, the error drift; plus the
        choice (``choose``).
    """
    rng = np.random.default_rng(seed)
    report: dict[str, Any] = {
        "folds": [],
        "candidates": {c.name: {"folds": []} for c in candidates},
    }
    plan = folds(zone, n_folds)
    for k, (train_split, eval_split) in enumerate(plan):
        train, held = _period(days, train_split), _period(days, eval_split)
        if not train.any() or not held.any():
            continue
        block = _Block(values[train], masks[train], values[held], masks[held])
        block.injected = _injected(block, names, rng)
        report["folds"].append({
            "train": [str(train_split.start), str(train_split.end)],
            "evaluation": [str(eval_split.start), str(eval_split.end)],
            "windows": {"train": int(train.sum()), "evaluation": int(held.sum())},
        })  # fmt: skip
        for candidate in candidates:
            logger.info("fold %d/%d: %s", k + 1, len(plan), candidate.name)
            fold = _fold(candidate, names, block, seed, with_stability=k == len(plan) - 1)
            report["candidates"][candidate.name]["folds"].append(fold)
    for candidate in candidates:
        entry = report["candidates"][candidate.name]
        entry.update(kind=candidate.kind, params=candidate.params)
        entry["summary"] = _summary(entry["folds"])
    report["choice"] = choose(report["candidates"])
    return report


@dataclass
class _Block:
    """Windows of one fold: training, clean evaluation, and the injected copies per type."""

    train_values: np.ndarray
    train_masks: np.ndarray
    values: np.ndarray
    masks: np.ndarray
    injected: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)


def _injected(
    block: _Block, names: list[str], rng: np.random.Generator
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Injected windows of each type, from a random share of the clean evaluation windows.

    Args:
        block: Windows of the fold.
        names: Feature order.
        rng: Random generator (which windows are injected).

    Returns:
        Windows and masks per anomaly type.
    """
    last = block.train_values[:, -1, :]
    high = {name: float(np.nanquantile(last[:, j], INJECTION_QUANTILE))
            for j, name in enumerate(names)}  # fmt: skip
    size = max(1, int(len(block.values) * INJECTED_SHARE))
    result = {}
    for kind in ANOMALY_TYPES:
        pick = rng.choice(len(block.values), size, replace=False)
        values, rows = inject(block.values[pick], names, kind, high)
        result[kind] = (values, block.masks[pick][rows])
    return result


def _fold(
    candidate: Candidate, names: list[str], block: _Block, seed: int, with_stability: bool
) -> dict[str, Any]:
    """Fit a candidate on a fold and measure how it detects the injected anomalies.

    Args:
        candidate: Configuration.
        names: Feature order.
        block: Windows of the fold.
        seed: Model seed.
        with_stability: Also fit it with ``seed + 1`` and compare the scores.

    Returns:
        Detection per type and on average, mean scores (train sample, evaluation), and the
        stability when asked.
    """
    scorer = _Scorer(candidate, names).fit(block.train_values, block.train_masks, seed)
    clean = scorer.score(block.values, block.masks)
    per_type = {
        kind: detection(clean, scorer.score(v, m)) for kind, (v, m) in block.injected.items()
    }
    fold: dict[str, Any] = {"types": per_type}
    for metric in ("roc_auc", "average_precision", "recall_at_1pct"):
        fold[metric] = float(np.mean([t[metric] for t in per_type.values()]))
    sample = slice(0, 5000)
    fold["train_score_mean"] = float(
        np.mean(scorer.score(block.train_values[sample], block.train_masks[sample]))
    )
    fold["evaluation_score_mean"] = float(np.mean(clean))
    if with_stability:
        other = _Scorer(candidate, names).fit(block.train_values, block.train_masks, seed + 1)
        fold["stability"] = stability(clean, other.score(block.values, block.masks))
    return fold


def _summary(fold_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Mean and standard error over the folds, per metric and per anomaly type."""
    if not fold_results:
        return {}

    def stats(series: list[float]) -> dict[str, float]:
        array = np.asarray(series, dtype=np.float64)
        sem = float(array.std(ddof=1) / np.sqrt(len(array))) if len(array) > 1 else 0.0
        return {"mean": float(array.mean()), "sem": sem}

    summary: dict[str, Any] = {
        metric: stats([f[metric] for f in fold_results])
        for metric in ("roc_auc", "average_precision", "recall_at_1pct")
    }
    summary["types"] = {
        kind: stats([f["types"][kind]["average_precision"] for f in fold_results])
        for kind in fold_results[0]["types"]
    }
    stable = [f["stability"] for f in fold_results if "stability" in f]
    summary["stability"] = stable[-1] if stable else None
    return summary


def choose(candidates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The simplest stable candidate within one standard error of the best average precision.

    Args:
        candidates: ``evaluate`` results per candidate name (``summary``, ``kind``).

    Returns:
        The chosen name, the reason, and the candidates set aside as unstable.
    """
    scored = {name: c for name, c in candidates.items() if c.get("summary")}
    unstable = [
        name for name, c in scored.items()
        if c["summary"]["stability"] and c["summary"]["stability"]["spearman"] < MIN_STABILITY
    ]  # fmt: skip
    eligible = {name: c for name, c in scored.items() if name not in unstable}
    if not eligible:
        return {"chosen": None, "reason": "no stable candidate", "unstable": unstable}
    best_name = max(eligible, key=lambda n: eligible[n]["summary"]["average_precision"]["mean"])
    best = eligible[best_name]["summary"]["average_precision"]
    floor = best["mean"] - best["sem"]
    close = [n for n, c in eligible.items() if c["summary"]["average_precision"]["mean"] >= floor]
    chosen = min(close, key=lambda n: (SIMPLICITY.index(eligible[n]["kind"]), n))
    return {
        "chosen": chosen,
        "best": best_name,
        "within_one_standard_error": sorted(close),
        "reason": (
            f"{chosen}: simplest stable candidate whose mean average precision is within one "
            f"standard error of the best ({best_name}, {best['mean']:.3f} +- {best['sem']:.3f})"
        ),
        "unstable": unstable,
    }


def evaluation_days(zone: ZoneConfig) -> Split:
    """Days the cross-validation reads: the train and validation periods, never the test."""
    return Split(zone.train.start, zone.validation.end)
