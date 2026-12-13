"""MLflow tracking and Model Registry for the trained versions.

Every training run is logged to MLflow (parameters, metrics, global SHAP importance, the
artifact and its ``metadata.json``) and registered as a version of the registered model
``<zone_id>-<model>``, tagged with the pipeline version name. MLflow is where versions are
compared and documented; the daily pipeline still loads the version pinned in its settings
from the object store, with its zone, feature and reference-prediction checks, so scoring
never depends on the MLflow server being up. Without ``MLFLOW_TRACKING_URI`` nothing is logged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from services.dma_pipeline.src.ais_dma.ml.registry import ArtifactMetadata

logger = logging.getLogger(__name__)
EXPERIMENT_PREFIX = "gold-ml"


def enabled() -> bool:
    """MLflow logging is on when a tracking server is configured."""
    return bool(os.environ.get("MLFLOW_TRACKING_URI"))


def registered_name(metadata: ArtifactMetadata) -> str:
    """Name of the registered model: one per zone and model kind."""
    return f"{metadata.zone_id}-{metadata.model}"


def _flat_metrics(metrics: dict[str, Any], prefix: str = "") -> dict[str, float]:
    """Numeric leaves of a nested metrics dict, as ``a.b.c`` keys (MLflow wants floats)."""
    flat: dict[str, float] = {}
    for key, value in metrics.items():
        name = f"{prefix}{key}"
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float):
            flat[name] = float(value)
        elif isinstance(value, dict):
            flat.update(_flat_metrics(value, f"{name}."))
    return flat


def _params(metadata: ArtifactMetadata) -> dict[str, str]:
    """Parameters and training provenance, as strings (MLflow limit: 500 characters)."""
    params = {f"param.{k}": v for k, v in metadata.params.items()}
    params.update({f"training.{k}": v for k, v in metadata.training.items()})
    params.update(
        version=metadata.version,
        zone_id=metadata.zone_id,
        feature_set_version=metadata.feature_set_version,
        n_features=len(metadata.feature_names),
        threshold=metadata.threshold,
    )
    return {key: str(value)[:500] for key, value in params.items()}


def log_version(metadata: ArtifactMetadata, model_bytes: bytes) -> str | None:
    """Log one stored version to MLflow and register it.

    A tracking failure is logged and swallowed: the version is already stored and usable,
    MLflow only documents it.

    Args:
        metadata: The stored version's metadata.
        model_bytes: The serialised model (same bytes as in the object store).

    Returns:
        The MLflow run id, or None when MLflow is disabled or unreachable.
    """
    if not enabled():
        return None
    try:
        return _log(metadata, model_bytes)
    except Exception as exc:  # the stored artifact stays valid whatever MLflow says
        logger.warning("MLflow logging of %s %s failed: %s", metadata.model, metadata.version, exc)
        return None


def _log(metadata: ArtifactMetadata, model_bytes: bytes) -> str:
    import mlflow

    mlflow.set_experiment(f"{EXPERIMENT_PREFIX}/{metadata.zone_id}")
    with mlflow.start_run(run_name=f"{metadata.model}-{metadata.version}") as run:
        mlflow.set_tags(
            {"model": metadata.model, "zone_id": metadata.zone_id, "version": metadata.version}
        )
        mlflow.log_params(_params(metadata))
        mlflow.log_metrics(_flat_metrics(metadata.metrics))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "metadata.json").write_text(json.dumps(metadata.__dict__, indent=2))
            (folder / metadata.model_file).write_bytes(model_bytes)
            mlflow.log_artifacts(directory, artifact_path="model")
        _register(mlflow, metadata, mlflow.get_artifact_uri("model"), run.info.run_id)
        return run.info.run_id


def metric_prefix(candidate: str) -> str:
    """MLflow-safe metric prefix of a candidate name.

    MLflow refuses "[", "=" and "," in metric names: ``attention[hidden=64,lr=0.001]`` becomes
    ``attention/hidden-64/lr-0.001``.

    Args:
        candidate: Candidate name, ``family[key=value,...]``.

    Returns:
        A prefix made of letters, digits, "_", "-", ".", "/" only.
    """
    readable = candidate.replace("[", "/").replace("]", "").replace("=", "-").replace(",", "/")
    return re.sub(r"[^\w\-./]", "_", readable)


def log_report(zone_id: str, name: str, report: dict[str, Any]) -> str | None:
    """Log a comparison report as an MLflow run (metrics per candidate, report as artifact).

    Args:
        zone_id: Zone of the report.
        name: Kind of report, also the run name.
        report: Output of ``evaluation.evaluate`` (``candidates``, ``choice``).

    Returns:
        The MLflow run id, or None when MLflow is disabled or unreachable.
    """
    if not enabled():
        return None
    try:
        import mlflow

        mlflow.set_experiment(f"{EXPERIMENT_PREFIX}/{zone_id}")
        with mlflow.start_run(run_name=name) as run:
            chosen = report.get("choice", {}).get("chosen")
            mlflow.set_tags({"zone_id": zone_id, "report": name, "chosen": str(chosen)})
            for candidate, entry in report.get("candidates", {}).items():
                summary = entry.get("summary") or {}
                mlflow.log_metrics(_flat_metrics(summary, f"{metric_prefix(candidate)}."))
            mlflow.log_dict(report, f"{name}.json")
            return run.info.run_id
    except Exception as exc:  # the report is already stored, MLflow only documents it
        logger.warning("MLflow logging of the %s report failed: %s", name, exc)
        return None


def _register(mlflow: Any, metadata: ArtifactMetadata, source: str, run_id: str) -> None:
    """Add a version to the registered model ``<zone>-<model>`` (created on first use).

    The artifacts are raw files, not an MLflow flavour, so the version points at the run's
    artifact folder instead of a logged model.
    """
    from mlflow.exceptions import MlflowException

    client = mlflow.MlflowClient()
    name = registered_name(metadata)
    try:
        client.create_registered_model(name, description="Gold ML anomaly model (cahier v2)")
    except MlflowException as exc:
        if exc.error_code != "RESOURCE_ALREADY_EXISTS":
            raise
    client.create_model_version(
        name,
        source=source,
        run_id=run_id,
        tags={"pipeline_version": metadata.version, "zone_id": metadata.zone_id},
    )
