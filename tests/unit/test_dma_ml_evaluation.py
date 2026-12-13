from datetime import date

import numpy as np
import pytest
from pyarrow import fs
from test_dma_ml import ZONE, _hours, history  # noqa: F401  (fixture)

from services.dma_pipeline.src.ais_dma.ml import evaluation, features, sequence, training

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


def test_detection_is_perfect_when_injected_scores_are_all_higher():
    result = evaluation.detection(np.linspace(0, 1, 200), np.full(20, 5.0))
    assert result == {"roc_auc": 1.0, "average_precision": 1.0, "recall_at_1pct": 1.0}


def test_identical_runs_are_fully_stable():
    scores = np.random.default_rng(0).normal(size=500)
    assert evaluation.stability(scores, scores) == {"spearman": 1.0, "top_alert_jaccard": 1.0}


def _candidate(kind: str, ap: float, sem: float, spearman: float = 0.95) -> dict:
    return {"kind": kind, "summary": {"average_precision": {"mean": ap, "sem": sem},
                                      "stability": {"spearman": spearman}}}  # fmt: skip


def test_the_simplest_model_within_one_standard_error_of_the_best_is_chosen():
    choice = evaluation.choose({
        "iforest": _candidate("iforest", 0.80, 0.02),
        "lstm": _candidate("lstm", 0.83, 0.02),
        "attention": _candidate("attention", 0.84, 0.03),
    })  # fmt: skip
    assert choice["best"] == "attention" and choice["chosen"] == "lstm"


def test_an_unstable_model_is_never_chosen():
    choice = evaluation.choose({
        "iforest": _candidate("iforest", 0.60, 0.01),
        "attention": _candidate("attention", 0.90, 0.01, spearman=0.4),
    })  # fmt: skip
    assert choice["chosen"] == "iforest" and choice["unstable"] == ["attention"]


def test_models_are_compared_on_the_same_folds_and_the_report_is_stored(history):  # noqa: F811
    # When the three candidates are cross-validated on the history
    report = training.evaluate_models(history, ZONE, n_folds=2, window=6, epochs=1)
    # Then each one has a result per fold, a summary, and one of them is chosen
    assert len(report["folds"]) == 2
    for entry in report["candidates"].values():
        assert len(entry["folds"]) == 2
        assert set(entry["summary"]["types"]) == set(evaluation.ANOMALY_TYPES)
        assert entry["summary"]["stability"] is not None
    assert report["choice"]["chosen"] in report["candidates"]
    # And the report is kept next to the model versions
    folder = f"{history.root}/ml_artifacts/test_zone/reports/model-selection"
    listed = history.filesystem.get_file_info(fs.FileSelector(folder))
    assert len(listed) == 1
