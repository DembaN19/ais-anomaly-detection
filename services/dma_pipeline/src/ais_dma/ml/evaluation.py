"""Model selection without labels: tuning and comparison by temporal cross-validation.

No vessel-hour is labelled, so no model can be scored on real anomalies. Four families are
tuned, then compared, on the same windows by the usual proxies of unsupervised anomaly
detection:

- Isolation Forest (AIS of the hour), LSTM and attention autoencoders (AIS of the last 24 h),
  and the multimodal LSTM (AIS + weather in input, AIS reconstructed). The first three are
  crossed with the weather afterwards (``weather_context``).
- **Injected anomalies**: known AIS anomalies are written into the last hour of held-out
  windows (speed spike, position jump, AIS gap, abrupt manoeuvre, and a stop in the middle of a
  passage, normal for an hour alone and only anomalous given the hours before). ROC AUC,
  average precision (AP) and the recall at a 1 % false-alarm rate, per type and on average.
- **Temporal cross-validation** (expanding window): each fold trains on the days before a
  block and evaluates on the block, never on the past (random folds would put neighbouring
  hours of a vessel on both sides).
- **Weather**: at the 1 % alert threshold, alert rate in rough weather over the rate in calm
  weather, raw and after the crossing (alerts explained by the weather set aside). Close to 1:
  the model does not alert on storms.
- **Seed stability**: rank correlation and top-1 % overlap between two seeds.
- **Robustness to noise**: the same agreement between the scores of the clean evaluation
  windows and of a noisier copy (each AIS value jittered by 5 %, 10 % of the past hours
  dropped): a model whose alerts move with the receiver noise is set aside like an unstable one.
- **Cleaning** (``cleaning``): every input is corrected as in production, and the training
  windows ending on a mostly flagged hour are left out.

Tuning is a successive halving: every configuration of ``SEARCH_SPACE`` is tried on the last
fold (the most data, the closest to production), the ``keep`` best of each family by AP go
through every fold. Each family's best cross-validated configuration is then compared
(``choose``): among the stable and robust ones whose mean AP is within one standard error of
the best, the simplest. The neural networks use Adam with gradient clipping, up to 30 passes
with early stopping on the last 10 % of the training days, with or without denoising (input
noise). The test period is never read: it only reports the chosen model.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import numpy as np

from services.dma_pipeline.src.ais_dma.ml import (
    cleaning,
    features,
    iforest,
    sequence,
    weather_context,
)
from services.dma_pipeline.src.ais_dma.ml.zones import Split, ZoneConfig

logger = logging.getLogger(__name__)

ANOMALY_TYPES = ("speed_spike", "position_jump", "ais_gap", "abrupt_manoeuvre", "sudden_stop")
INJECTION_QUANTILE = 0.995  # injected values: as high as the top 0.5 % of the training hours
INJECTED_SHARE = 0.1  # injected windows per clean window of an evaluation block
FALSE_ALARM_RATE = 0.01
MIN_STABILITY = 0.8
MIN_ROBUSTNESS = 0.8
JITTER = 0.05  # relative noise of each AIS value in the robustness test
DROPPED_HOURS = 0.1  # share of the past hours of a window removed in the robustness test
MOVING_KNOTS = 8.0  # a window "under way" before a sudden stop
EARLY_STOPPING_SHARE = 0.1  # last training days held out to stop the neural networks
MAX_EPOCHS = 30
FAMILIES = ("iforest", "lstm", "lstm_weather", "attention")  # simplest first


@dataclass(frozen=True)
class Candidate:
    """A model configuration to compare.

    Attributes:
        family: One of ``FAMILIES`` (the simplicity order of the choice).
        kind: "iforest", "lstm" or "attention".
        with_weather: The weather features are inputs too (multimodal).
        params: Hyperparameters of the configuration.
    """

    family: str
    kind: str
    with_weather: bool = False
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        """Family and hyperparameters, e.g. ``lstm[hidden=32,lr=0.001]``."""
        values = ",".join(f"{k}={v}" for k, v in sorted(self.params.items()))
        return f"{self.family}[{values}]"

    def inputs(self) -> list[str]:
        """Features the candidate reads."""
        return features.AIS_FEATURES + (features.WEATHER_FEATURES if self.with_weather else [])


def _grid(family: str, kind: str, with_weather: bool, **axes: list[Any]) -> list[Candidate]:
    """Every combination of the hyperparameter values of ``axes``."""
    combos: list[dict[str, Any]] = [{}]
    for key, options in axes.items():
        combos = [{**combo, key: option} for combo in combos for option in options]
    return [Candidate(family, kind, with_weather, combo) for combo in combos]


SEARCH_SPACE: tuple[Candidate, ...] = (
    *_grid("iforest", "iforest", False, n_estimators=[100, 300], max_samples=[256, 512, 1024],
           max_features=[0.5, 0.7, 1.0]),
    *_grid("lstm", "lstm", False, hidden=[16, 32, 64, 128], lr=[1e-3, 3e-3], noise=[0.0, 0.1]),
    *_grid("lstm_weather", "lstm", True, hidden=[16, 32, 64], lr=[1e-3, 3e-3]),
    *_grid("attention", "attention", False, hidden=[32, 64, 128], lr=[3e-4, 1e-3],
           noise=[0.0, 0.1]),
)  # fmt: skip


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
        stop is only injected into windows under way, an abrupt manoeuvre into hours under way).
    """
    rows = np.arange(len(values))
    if kind == "sudden_stop":
        sog = values[:, :-1, _column(names, "sog_mean")]
        with np.errstate(invalid="ignore"):
            moving = np.nanmean(sog, axis=1) >= MOVING_KNOTS
        rows = rows[np.nan_to_num(moving, nan=False).astype(bool)]
    elif kind == "abrupt_manoeuvre":
        # At rest the cleaning zeroes the course changes (GPS jitter): a manoeuvre injected
        # there would be erased before the model sees it, penalising the cleaned models only.
        with np.errstate(invalid="ignore"):
            moving = values[:, -1, _column(names, "sog_max")] >= cleaning.AT_REST_KNOTS
        rows = rows[moving]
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
    """A fitted candidate that scores and explains windows (the forest reads the last hour)."""

    def __init__(self, candidate: Candidate, names: list[str], clean: bool = True) -> None:
        """Unfitted scorer of a candidate for windows with the ``names`` features.

        With ``clean``, every input goes through ``cleaning.correct`` first, as in production.
        """
        self.candidate = candidate
        self.inputs = candidate.inputs()
        self.index = [names.index(name) for name in self.inputs]
        self.clean = clean
        self.model: Any = None

    def _view(self, values: np.ndarray) -> np.ndarray:
        """The candidate's inputs of each window, corrected when cleaning is on."""
        own = values[:, :, self.index]
        return cleaning.correct(own, self.inputs) if self.clean else own

    def _rows(self, values: np.ndarray) -> np.ndarray:
        """Last hour of each window, the candidate's inputs only (the forest's rows)."""
        return self._view(values[:, -1:, :])[:, 0, :].astype(np.float64)

    def fit(self, block: _Block, seed: int) -> _Scorer:
        """Fit on the fold's training windows; returns itself."""
        params = self.candidate.params
        if self.candidate.kind == "iforest":
            rows = self._rows(block.train_values)
            capped = {**params, "max_samples": min(params["max_samples"], len(rows))}
            self.model = iforest.build_pipeline(capped, seed).fit(rows)
            return self
        fit, stop = block.early_stopping_split()
        self.model = sequence.fit(
            self._view(block.train_values[fit]), block.train_masks[fit], self.inputs,
            self.candidate.kind, hidden=params["hidden"], epochs=MAX_EPOCHS, seed=seed,
            targets=features.AIS_FEATURES, lr=params["lr"], noise=params.get("noise", 0.0),
            early_stopping=(self._view(block.train_values[stop]), block.train_masks[stop]),
        )  # fmt: skip
        return self

    def score(self, values: np.ndarray, masks: np.ndarray) -> np.ndarray:
        """Anomaly score of each window (higher is more unusual)."""
        if len(values) == 0:
            return np.zeros(0)
        if self.candidate.kind == "iforest":
            return iforest.anomaly_score(self.model, self._rows(values))
        return self.model.score(self._view(values), masks)

    def explain(self, values: np.ndarray, masks: np.ndarray) -> list[str]:
        """Explanation of each window, strongest feature first (SHAP or reconstruction)."""
        if len(values) == 0:
            return []
        if self.candidate.kind == "iforest":
            return iforest.explain(self.model, self._rows(values), self.inputs)
        return self.model.explain(self._view(values), masks)


@dataclass
class _Block:
    """Windows of one fold: training, clean evaluation, injected copies, rough weather."""

    train_values: np.ndarray
    train_masks: np.ndarray
    train_days: np.ndarray
    values: np.ndarray
    masks: np.ndarray
    injected: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    rough: np.ndarray | None = None
    noisy: tuple[np.ndarray, np.ndarray] | None = None
    clean: bool = True

    def early_stopping_split(self) -> tuple[np.ndarray, np.ndarray]:
        """Training windows to fit on, and those of the last training days to stop on."""
        return early_stopping_split(self.train_days)


def early_stopping_split(days: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Windows of the first 90 % of the training days, and of the last 10 % (to stop on).

    Args:
        days: Day (ordinal) each training window ends on.

    Returns:
        Two boolean masks: fit, stop (later days than every fit day).
    """
    unique = np.unique(days)
    cut = unique[max(1, int(len(unique) * (1 - EARLY_STOPPING_SHARE))) - 1]
    return days <= cut, days > cut


def perturb(
    values: np.ndarray, masks: np.ndarray, names: list[str], rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    """A noisier copy of windows: AIS values jittered, some past hours dropped.

    Mimics a worse reception of the same voyages: each AIS value is multiplied by 1 + N(0,
    ``JITTER``), and ``DROPPED_HOURS`` of the hours before the last one are removed (the last
    hour, the one scored, stays). The weather is left as it was.

    Args:
        values: Windows (n, window, f), raw values.
        masks: Present hours (n, window).
        names: Feature order.
        rng: Random generator.

    Returns:
        The perturbed windows and masks.
    """
    out, kept = values.copy(), masks.copy()
    ais = [names.index(name) for name in features.AIS_FEATURES if name in names]
    out[:, :, ais] *= 1 + rng.normal(0.0, JITTER, size=out[:, :, ais].shape).astype(out.dtype)
    dropped = rng.random(kept[:, :-1].shape) < DROPPED_HOURS
    kept[:, :-1][dropped] = 0
    out[:, :-1, :][dropped] = np.nan
    return out, kept


def _period(days: np.ndarray, split: Split) -> np.ndarray:
    """Windows ending in a period."""
    return (days >= split.start.toordinal()) & (days <= split.end.toordinal())


def _make_block(
    values: np.ndarray, masks: np.ndarray, days: np.ndarray, names: list[str],
    train_split: Split, eval_split: Split, seed: int, clean: bool = True,
) -> _Block | None:  # fmt: skip
    """Windows of a fold, with their injected anomalies and the rough weather of each.

    Args:
        values: All windows (n, window, f).
        masks: Present hours.
        days: Day (ordinal) each window ends on.
        names: Feature order of the windows.
        train_split: Training days of the fold.
        eval_split: Evaluation block of the fold.
        seed: Seed of the injected windows (the same for every candidate).
        clean: Leave out the training windows ending on a mostly flagged hour.

    Returns:
        The block, or None when a side of the fold has no window.
    """
    train, held = _period(days, train_split), _period(days, eval_split)
    if clean:
        train &= cleaning.keep_for_training(values[:, -1, :], names)
    if not train.any() or not held.any():
        return None
    block = _Block(values[train], masks[train], days[train], values[held], masks[held])
    block.clean = clean
    block.injected = _injected(
        block, names, np.random.default_rng([seed, eval_split.start.toordinal()])
    )
    block.rough = _rough(block, names)
    return block


def _rough(block: _Block, names: list[str]) -> np.ndarray | None:
    """Rough weather of the last hour of each evaluation window (training-fold thresholds)."""
    if not all(name in names for name in weather_context.SEVERITY_FEATURES):
        return None
    index = [names.index(name) for name in weather_context.SEVERITY_FEATURES]
    limits = weather_context.thresholds(block.train_values[:, -1, :][:, index].astype(np.float64))
    last = block.values[:, -1, :]
    rough = np.zeros(len(last), dtype=bool)
    for name, limit in limits.items():
        column = np.nan_to_num(last[:, names.index(name)].astype(np.float64), nan=-np.inf)
        rough |= column >= limit
    return rough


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


def weather_alerts(
    clean: np.ndarray, rough: np.ndarray, explanations: list[str], alerts: np.ndarray
) -> dict[str, float]:
    """Alerts in rough versus calm weather at the 1 % threshold, before and after the crossing.

    Args:
        clean: Scores of the clean evaluation windows.
        rough: Rough weather of each of them.
        explanations: Explanation of each alert (in the order of ``np.flatnonzero(alerts)``).
        alerts: Alert of each window.

    Returns:
        Alert rates in rough and calm weather, their ratio, the share of alerts the weather
        explains, and the ratio once those are set aside.
    """
    explained = np.zeros(len(clean), dtype=bool)
    flags = weather_context.explained(np.ones(len(explanations), bool), explanations,
                                      rough[alerts])  # fmt: skip
    explained[np.flatnonzero(alerts)] = np.array(flags, dtype=bool)
    calm_rate = float(np.mean(alerts[~rough])) if (~rough).any() else 0.0
    rough_rate = float(np.mean(alerts[rough])) if rough.any() else 0.0
    kept_rough = float(np.mean((alerts & ~explained)[rough])) if rough.any() else 0.0
    return {
        "rough_alert_rate": rough_rate,
        "calm_alert_rate": calm_rate,
        "rough_calm_ratio": rough_rate / calm_rate if calm_rate else None,
        "weather_explained_share": float(explained.sum() / max(1, alerts.sum())),
        "rough_calm_ratio_after_crossing": kept_rough / calm_rate if calm_rate else None,
    }


def _fold(candidate: Candidate, names: list[str], block: _Block, seed: int) -> dict[str, Any]:
    """Fit a candidate on a fold and measure detection and the weather behaviour.

    Args:
        candidate: Configuration.
        names: Feature order.
        block: Windows of the fold.
        seed: Model seed.

    Returns:
        Detection per type and on average, the weather measures, and the scores of the clean
        windows (``_clean``, removed before the report).
    """
    scorer = _Scorer(candidate, names, block.clean).fit(block, seed)
    clean = scorer.score(block.values, block.masks)
    per_type = {
        kind: detection(clean, scorer.score(v, m)) for kind, (v, m) in block.injected.items()
    }
    fold: dict[str, Any] = {"types": per_type, "_clean": clean}
    for metric in ("roc_auc", "average_precision", "recall_at_1pct"):
        fold[metric] = float(np.mean([t[metric] for t in per_type.values()]))
    if candidate.kind != "iforest":
        fold["epochs_run"] = scorer.model.epochs_run
    if block.noisy is not None:
        fold["robustness"] = stability(clean, scorer.score(*block.noisy))
    if block.rough is not None:
        alerts = clean >= np.quantile(clean, 1 - FALSE_ALARM_RATE)
        texts = scorer.explain(block.values[alerts], block.masks[alerts])
        fold["weather"] = weather_alerts(clean, block.rough, texts, alerts)
    return fold


def evaluate(
    values: np.ndarray,
    masks: np.ndarray,
    days: np.ndarray,
    names: list[str],
    zone: ZoneConfig,
    search: tuple[Candidate, ...] = SEARCH_SPACE,
    n_folds: int = 4,
    seed: int = 0,
    keep: int = 2,
    clean: bool = True,
) -> dict[str, Any]:
    """Tune each family by successive halving, cross-validate the finalists, choose.

    Args:
        values: Windows of the train and validation periods (n, window, f), raw values.
        masks: Present hours (n, window).
        days: Day (ordinal) each window ends on.
        names: Feature order of the windows (AIS, then weather).
        zone: Zone configuration (periods).
        search: Configurations to try.
        n_folds: Number of temporal folds.
        seed: Seed of the models and of the injected windows.
        keep: Configurations of each family kept after the screening on the last fold.
        clean: Apply the cleaning (``cleaning``); False measures the models on raw inputs.

    Returns:
        The screening (AP of every configuration on the last fold), the cross-validated
        finalists, each family's best, and the choice.
    """
    plan = folds(zone, n_folds)
    last = _make_block(values, masks, days, names, *plan[-1], seed, clean)
    if last is None:
        raise ValueError(f"{zone.zone_id}: no window in the last fold")
    last.noisy = perturb(last.values, last.masks, names, np.random.default_rng([seed, 7]))
    screening = {}
    for candidate in search:
        logger.info("screening %s", candidate.name)
        screening[candidate.name] = (candidate, _fold(candidate, names, last, seed))
    finalists = _finalists(screening, keep)
    logger.info("finalists: %s", ", ".join(c.name for c in finalists))
    results = {c.name: {"folds": {}} for c in finalists}
    for c in finalists:
        logger.info("stability (seed %d): %s", seed + 1, c.name)
        fold = screening[c.name][1]
        other = _Scorer(c, names, clean).fit(last, seed + 1)
        fold["stability"] = stability(fold["_clean"], other.score(last.values, last.masks))
        results[c.name]["folds"][len(plan) - 1] = fold
    del last
    for k, split in enumerate(plan[:-1]):
        block = _make_block(values, masks, days, names, *split, seed, clean)
        if block is None:
            continue
        for c in finalists:
            logger.info("fold %d/%d: %s", k + 1, len(plan), c.name)
            results[c.name]["folds"][k] = _fold(c, names, block, seed)
    return _report(plan, screening, finalists, results)


def _finalists(screening: dict[str, tuple[Candidate, dict]], keep: int) -> list[Candidate]:
    """The ``keep`` best configurations of each family by AP on the screening fold."""
    chosen = []
    for family in FAMILIES:
        ranked = sorted(
            (c for c, _ in screening.values() if c.family == family),
            key=lambda c: -screening[c.name][1]["average_precision"],
        )
        chosen.extend(ranked[:keep])
    return chosen


def _report(
    plan: list[tuple[Split, Split]],
    screening: dict[str, tuple[Candidate, dict]],
    finalists: list[Candidate],
    results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """JSON report: folds, screening, finalists with their summaries, best per family, choice."""
    for c in finalists:
        entry = results[c.name]
        ordered = [entry["folds"][k] for k in sorted(entry["folds"])]
        for fold in ordered:
            fold.pop("_clean", None)
        entry.update(family=c.family, kind=c.kind, with_weather=c.with_weather, params=c.params,
                     simplicity=FAMILIES.index(c.family), folds=ordered,
                     summary=_summary(ordered))  # fmt: skip
    best = {}
    for family in FAMILIES:
        members = [n for n in results if results[n]["family"] == family]
        if members:
            best[family] = max(
                members, key=lambda n: results[n]["summary"]["average_precision"]["mean"]
            )
    return {
        "folds": [{"train": [str(t.start), str(t.end)], "evaluation": [str(e.start), str(e.end)]}
                  for t, e in plan],
        "screening": {name: fold["average_precision"] for name, (_, fold) in screening.items()},
        "candidates": results,
        "best_per_family": best,
        "choice": choose({best[f]: results[best[f]] for f in best}),
    }  # fmt: skip


def _summary(fold_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Mean and standard error over the folds, per metric, per anomaly type, for the weather."""
    if not fold_results:
        return {}

    def stats(series: list[float | None]) -> dict[str, float] | None:
        kept = [v for v in series if v is not None]
        if not kept:
            return None
        array = np.asarray(kept, dtype=np.float64)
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
    weather = [f["weather"] for f in fold_results if "weather" in f]
    if weather:
        summary["weather"] = {key: stats([w[key] for w in weather]) for key in weather[0]}
    stable = [f["stability"] for f in fold_results if "stability" in f]
    summary["stability"] = stable[-1] if stable else None
    robust = [f["robustness"] for f in fold_results if "robustness" in f]
    summary["robustness"] = robust[-1] if robust else None
    return summary


def choose(candidates: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The simplest stable, robust candidate within one standard error of the best AP.

    Args:
        candidates: Cross-validated results per name (``summary``, ``simplicity``: lower is
            simpler).

    Returns:
        The chosen name, the reason, and the candidates set aside as unstable (seed) or
        fragile (noise).
    """
    scored = {name: c for name, c in candidates.items() if c.get("summary")}

    def below(name: str, key: str, floor: float) -> bool:
        measure = scored[name]["summary"].get(key)
        return bool(measure) and measure["spearman"] < floor

    unstable = [name for name in scored if below(name, "stability", MIN_STABILITY)]
    fragile = [name for name in scored if below(name, "robustness", MIN_ROBUSTNESS)]
    eligible = {n: c for n, c in scored.items() if n not in unstable and n not in fragile}
    if not eligible:
        return {"chosen": None, "reason": "no stable and robust candidate",
                "unstable": unstable, "fragile": fragile}  # fmt: skip
    best_name = max(eligible, key=lambda n: eligible[n]["summary"]["average_precision"]["mean"])
    best = eligible[best_name]["summary"]["average_precision"]
    floor = best["mean"] - best["sem"]
    close = [n for n, c in eligible.items() if c["summary"]["average_precision"]["mean"] >= floor]
    chosen = min(close, key=lambda n: (eligible[n]["simplicity"], n))
    return {
        "chosen": chosen,
        "best": best_name,
        "within_one_standard_error": sorted(close),
        "reason": (
            f"{chosen}: simplest stable and robust candidate whose mean average precision is "
            f"within one standard error of the best ({best_name}, {best['mean']:.3f} +- "
            f"{best['sem']:.3f})"
        ),
        "unstable": unstable,
        "fragile": fragile,
    }


def evaluation_days(zone: ZoneConfig) -> Split:
    """Days the cross-validation reads: the train and validation periods, never the test."""
    return Split(zone.train.start, zone.validation.end)
