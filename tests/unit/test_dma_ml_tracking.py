import re

import pytest

from services.dma_pipeline.src.ais_dma.ml import tracking

# Characters MLflow accepts in a metric name.
MLFLOW_NAME = re.compile(r"^[\w\-. /:]+$")


@pytest.mark.parametrize(
    ("candidate", "prefix"),
    [
        ("attention[hidden=64,lr=0.001]", "attention/hidden-64/lr-0.001"),
        (
            "iforest[max_features=1.0,max_samples=512,n_estimators=100]",
            "iforest/max_features-1.0/max_samples-512/n_estimators-100",
        ),
        ("lstm", "lstm"),
    ],
)
def test_candidate_names_become_metric_prefixes_mlflow_accepts(candidate: str, prefix: str) -> None:
    # Given a candidate name of the model-selection report
    # When it is turned into a metric prefix
    result = tracking.metric_prefix(candidate)
    # Then it stays readable and MLflow accepts it
    assert result == prefix and MLFLOW_NAME.match(f"{result}.average_precision.mean")
