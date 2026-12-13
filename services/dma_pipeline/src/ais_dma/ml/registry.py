"""Versioned model artifacts in the object store, one folder per zone, model and version.

``ml_artifacts/<zone_id>/<model>/<version>/`` holds the serialised model and ``metadata.json``
(feature order, threshold, training period and data fingerprint, parameters, metrics, library
versions and a reference prediction). A version is immutable: saving it twice is refused.
The pipeline scores with the version pinned in the environment, so a rollback is a change of
pin, never a retraining; loading checks the zone, the feature order and replays the reference
prediction before anything is scored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pyarrow import fs

from services.dma_pipeline.src.ais_dma.io import exists

METADATA = "metadata.json"


class ArtifactError(RuntimeError):
    """An artifact is missing, already exists, or fails its load checks."""


@dataclass
class ArtifactMetadata:
    """Everything needed to reload, check and explain a model version."""

    model: str
    version: str
    zone_id: str
    model_file: str
    feature_names: list[str]
    feature_set_version: str
    threshold: float
    params: dict[str, Any]
    training: dict[str, Any]
    metrics: dict[str, Any]
    reference_inputs: list[list[float | None]]
    reference_outputs: list[float]
    libraries: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def artifact_dir(root: str, zone_id: str, model: str, version: str) -> str:
    """Folder of one model version."""
    return f"{root}/ml_artifacts/{zone_id}/{model}/{version}"


def _write(filesystem: fs.FileSystem, path: str, content: bytes) -> None:
    if isinstance(filesystem, fs.LocalFileSystem):
        filesystem.create_dir(path.rsplit("/", 1)[0], recursive=True)
    with filesystem.open_output_stream(path) as sink:
        sink.write(content)


def _read(filesystem: fs.FileSystem, path: str) -> bytes:
    with filesystem.open_input_stream(path) as source:
        return source.read()


def save(
    filesystem: fs.FileSystem, root: str, metadata: ArtifactMetadata, model_bytes: bytes
) -> str:
    """Store a new model version (model file first, metadata last: it marks completion).

    Args:
        filesystem: Target filesystem.
        root: Store root.
        metadata: Description of the version.
        model_bytes: Serialised model.

    Returns:
        The folder of the version.

    Raises:
        ArtifactError: If the version already exists (versions are immutable).
    """
    directory = artifact_dir(root, metadata.zone_id, metadata.model, metadata.version)
    if exists(filesystem, f"{directory}/{METADATA}"):
        raise ArtifactError(f"{directory} already exists: versions are immutable")
    _write(filesystem, f"{directory}/{metadata.model_file}", model_bytes)
    _write(filesystem, f"{directory}/{METADATA}", json.dumps(metadata.__dict__, indent=2).encode())
    return directory


def save_report(
    filesystem: fs.FileSystem, root: str, zone_id: str, name: str, report: dict[str, Any]
) -> str:
    """Store a comparison report of a zone (JSON, named after its creation time).

    Args:
        filesystem: Store.
        root: Store root.
        zone_id: Zone of the report.
        name: Kind of report (folder), e.g. "model-selection".
        report: JSON-serialisable content with a ``created_at``.

    Returns:
        The path written.
    """
    stamp = str(report["created_at"]).replace(":", "-")
    path = f"{root}/ml_artifacts/{zone_id}/reports/{name}/{stamp}.json"
    _write(filesystem, path, json.dumps(report, indent=2, default=str).encode())
    return path


def load(
    filesystem: fs.FileSystem, root: str, zone_id: str, model: str, version: str
) -> tuple[ArtifactMetadata, bytes]:
    """Read a model version.

    Returns:
        Its metadata and the serialised model.

    Raises:
        ArtifactError: If the version does not exist.
    """
    directory = artifact_dir(root, zone_id, model, version)
    if not exists(filesystem, f"{directory}/{METADATA}"):
        raise ArtifactError(f"{directory}: no such model version")
    metadata = ArtifactMetadata(**json.loads(_read(filesystem, f"{directory}/{METADATA}")))
    return metadata, _read(filesystem, f"{directory}/{metadata.model_file}")


def list_versions(filesystem: fs.FileSystem, root: str, zone_id: str, model: str) -> list[str]:
    """Complete versions of a model (those with a metadata file), sorted."""
    selector = fs.FileSelector(f"{root}/ml_artifacts/{zone_id}/{model}", allow_not_found=True)
    return sorted(
        info.base_name
        for info in filesystem.get_file_info(selector)
        if info.type == fs.FileType.Directory and exists(filesystem, f"{info.path}/{METADATA}")
    )


def check_reference(metadata: ArtifactMetadata, outputs: list[float], tolerance: float) -> None:
    """Compare a replayed reference prediction with the stored one.

    Raises:
        ArtifactError: If a value differs by more than ``tolerance`` (wrong file, library
            version change, corrupted artifact).
    """
    expected = metadata.reference_outputs
    if len(outputs) != len(expected):
        raise ArtifactError(f"{metadata.model} {metadata.version}: reference size differs")
    worst = max((abs(a - b) for a, b in zip(outputs, expected, strict=True)), default=0.0)
    if worst > tolerance:
        raise ArtifactError(
            f"{metadata.model} {metadata.version}: reference prediction differs by {worst:.3g}"
        )


def check_compatible(
    metadata: ArtifactMetadata, zone_id: str, feature_set_version: str, columns: list[str]
) -> None:
    """Refuse a model of another zone, of another feature set, or needing absent columns.

    Raises:
        ArtifactError: On a zone, feature-set or column mismatch.
    """
    name = f"{metadata.model} {metadata.version}"
    if metadata.zone_id != zone_id:
        raise ArtifactError(
            f"{name} was trained on {metadata.zone_id}, not {zone_id}: "
            "apply it elsewhere only on purpose"
        )
    if metadata.feature_set_version != feature_set_version:
        raise ArtifactError(
            f"{name} uses feature set {metadata.feature_set_version}, "
            f"the pipeline produces {feature_set_version}: retrain or pin another version"
        )
    missing = [f for f in metadata.feature_names if f not in columns]
    if missing:
        raise ArtifactError(f"{name}: features {missing} are not produced")
