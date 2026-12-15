import json
from datetime import date

import numpy as np
import pytest
from pyarrow import fs
from test_dma_ml import ZONE, _hours, history  # noqa: F401  (fixture)

from services.dma_pipeline.src.ais_dma.ml import cleaning, evaluation, features, sequence, training

pytest.importorskip("sklearn")
pytest.importorskip("torch")

NAMES = features.AIS_FEATURES


def _windows(n_vessels: int = 3) -> tuple[np.ndarray, np.ndarray]:
    table = _hours(date(2025, 1, 1), n_vessels, np.random.default_rng(0))
    values, masks, _ = sequence.build_windows(table, NAMES, 6)
    return values, masks


def test_folds_train_on_the_past_only_and_never_read_the_test_period():
    plan = evaluation.folds(ZONE, n_folds=2)
    assert len(plan) == 2
    for train, held in plan:
        assert train.start == ZONE.train.start and train.end < held.start
        assert held.end <= ZONE.validation.end < ZONE.test.start
    assert plan[0][1].end < plan[1][1].start  # consecutive blocks, no overlap


@pytest.mark.parametrize("kind", evaluation.ANOMALY_TYPES)
def test_an_injected_anomaly_only_changes_the_last_hour(kind):
    values, _ = _windows()
    values[:, :, NAMES.index("sog_mean")] = 12.0  # under way, so a stop can be injected
    high = {name: 20.0 for name in NAMES}
    injected, rows = evaluation.inject(values, NAMES, kind, high)
    assert len(rows) == len(values)
    np.testing.assert_array_equal(injected[:, :-1], values[rows, :-1])
    assert not np.array_equal(injected[:, -1], values[rows, -1])


def test_a_sudden_stop_is_only_injected_into_windows_under_way():
    values, _ = _windows()
    values[:, :, NAMES.index("sog_mean")] = 0.5  # moored
    values[:2, :, NAMES.index("sog_mean")] = 12.0
    _, rows = evaluation.inject(values, NAMES, "sudden_stop", {n: 20.0 for n in NAMES})
    assert rows.tolist() == [0, 1]


def test_an_abrupt_manoeuvre_is_only_injected_into_hours_under_way():
    # At rest the cleaning zeroes the course changes (GPS jitter): a manoeuvre injected there
    # would be erased before the model sees it, and the evaluation would penalise the cleaning.
    values, _ = _windows()
    values[:, -1, NAMES.index("sog_max")] = cleaning.AT_REST_KNOTS / 2
    values[:2, -1, NAMES.index("sog_max")] = 12.0
    _, rows = evaluation.inject(values, NAMES, "abrupt_manoeuvre", {n: 20.0 for n in NAMES})
    assert rows.tolist() == [0, 1]


def test_an_injected_abrupt_manoeuvre_survives_the_cleaning():
    values, _ = _windows()
    values[:, -1, NAMES.index("sog_max")] = 12.0
    injected, _ = evaluation.inject(values, NAMES, "abrupt_manoeuvre", {n: 20.0 for n in NAMES})
    corrected = cleaning.correct(injected, NAMES)
    assert (corrected[:, -1, NAMES.index("course_change_max_deg")] == 175.0).all()


def test_detection_is_perfect_when_injected_scores_are_all_higher():
    result = evaluation.detection(np.linspace(0, 1, 200), np.full(20, 5.0))
    assert result == {"roc_auc": 1.0, "average_precision": 1.0, "recall_at_1pct": 1.0}


def test_identical_runs_are_fully_stable():
    scores = np.random.default_rng(0).normal(size=500)
    assert evaluation.stability(scores, scores) == {"spearman": 1.0, "top_alert_jaccard": 1.0}


def _candidate(
    simplicity: int, ap: float, sem: float, spearman: float = 0.95, robust: float = 0.95
) -> dict:
    return {"simplicity": simplicity, "summary": {"average_precision": {"mean": ap, "sem": sem},
                                                  "stability": {"spearman": spearman},
                                                  "robustness": {"spearman": robust}}}  # fmt: skip


def test_the_simplest_model_within_one_standard_error_of_the_best_is_chosen():
    choice = evaluation.choose({
        "iforest": _candidate(0, 0.80, 0.02),
        "lstm": _candidate(1, 0.83, 0.02),
        "attention": _candidate(3, 0.84, 0.03),
    })  # fmt: skip
    assert choice["best"] == "attention" and choice["chosen"] == "lstm"


def test_an_unstable_model_is_never_chosen():
    choice = evaluation.choose({
        "iforest": _candidate(0, 0.60, 0.01),
        "attention": _candidate(3, 0.90, 0.01, spearman=0.4),
    })  # fmt: skip
    assert choice["chosen"] == "iforest" and choice["unstable"] == ["attention"]


def test_a_model_whose_alerts_move_with_the_noise_is_never_chosen():
    # Given the best model, whose ranking changes when the reception gets noisier
    candidates = {
        "iforest": _candidate(0, 0.60, 0.01),
        "attention": _candidate(3, 0.90, 0.01, robust=0.5),
    }
    # When the model is chosen
    choice = evaluation.choose(candidates)
    # Then the fragile one is set aside
    assert choice["chosen"] == "iforest" and choice["fragile"] == ["attention"]


def test_the_noisy_copy_keeps_the_scored_hour_and_drops_some_past_hours():
    # Given clean windows
    values, masks = _windows()
    # When a noisier reception is simulated
    noisy, kept = evaluation.perturb(values, masks, NAMES, np.random.default_rng(0))
    # Then the last hour is always there, some past hours are gone, values are jittered
    assert kept[:, -1].all() and (kept[:, :-1] == 0).any()
    assert np.isnan(noisy[kept == 0]).all()
    present = kept[:, -1].astype(bool)
    assert not np.allclose(noisy[present, -1], values[present, -1])


def test_the_search_space_tunes_every_family_including_the_multimodal_one():
    families = {c.family for c in evaluation.SEARCH_SPACE}
    assert families == set(evaluation.FAMILIES)
    multimodal = [c for c in evaluation.SEARCH_SPACE if c.family == "lstm_weather"]
    assert all(set(features.WEATHER_FEATURES) <= set(c.inputs()) for c in multimodal)
    assert len({c.name for c in evaluation.SEARCH_SPACE}) == len(evaluation.SEARCH_SPACE)


def test_alerts_explained_by_the_weather_are_set_aside_in_the_rough_calm_ratio():
    # Given 4 windows in rough weather and 4 in calm weather, 2 alerts in each
    clean = np.arange(8.0)
    rough = np.array([True] * 4 + [False] * 4)
    alerts = np.array([True, True, False, False, True, True, False, False])
    manoeuvre = json.dumps([{"feature": "course_change_max_deg", "value": 1.0, "error": 2.0}])
    gap = json.dumps([{"feature": "n_gaps", "value": 1.0, "error": 2.0}])
    # When one rough alert is led by a manoeuvre
    result = evaluation.weather_alerts(clean, rough, [manoeuvre, gap, manoeuvre, gap], alerts)
    # Then it is explained, and only the other rough alert is left against the calm ones
    assert result["rough_calm_ratio"] == 1.0
    assert result["weather_explained_share"] == 0.25
    assert result["rough_calm_ratio_after_crossing"] == 0.5


def test_early_stopping_holds_out_the_last_training_days():
    days = np.repeat(np.arange(20), 3)
    fit, stop = evaluation.early_stopping_split(days)
    assert days[fit].max() < days[stop].min() and set(days[stop]) == {18, 19}


SMALL_SEARCH = (
    evaluation.Candidate("iforest", "iforest", False,
                         {"n_estimators": 50, "max_samples": 64, "max_features": 1.0}),
    evaluation.Candidate("iforest", "iforest", False,
                         {"n_estimators": 50, "max_samples": 128, "max_features": 0.7}),
    evaluation.Candidate("lstm", "lstm", False, {"hidden": 8, "lr": 1e-3}),
    evaluation.Candidate("lstm_weather", "lstm", True, {"hidden": 8, "lr": 1e-3}),
    evaluation.Candidate("attention", "attention", False, {"hidden": 8, "lr": 1e-3}),
)  # fmt: skip


def test_models_are_tuned_then_compared_on_the_same_folds(history):  # noqa: F811
    # When the families are tuned and cross-validated on the history
    report = training.evaluate_models(history, ZONE, n_folds=2, window=6, windows_per_day=40,
                                      search=SMALL_SEARCH)  # fmt: skip
    # Then every configuration was screened, the best of each family went through every fold
    assert len(report["screening"]) == len(SMALL_SEARCH)
    assert set(report["best_per_family"]) == set(evaluation.FAMILIES)
    for entry in report["candidates"].values():
        assert len(entry["folds"]) == 2
        assert set(entry["summary"]["types"]) == set(evaluation.ANOMALY_TYPES)
        assert entry["summary"]["stability"] is not None
        assert entry["summary"]["robustness"] is not None
        assert "rough_calm_ratio" in entry["summary"]["weather"]
    assert report["choice"]["chosen"] in report["best_per_family"].values()
    assert report["cleaning"] == cleaning.CLEANING_VERSION
    # And the report is kept next to the model versions
    folder = f"{history.root}/ml_artifacts/test_zone/reports/model-selection"
    assert len(history.filesystem.get_file_info(fs.FileSelector(folder))) == 1
