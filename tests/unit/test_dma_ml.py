import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pyarrow as pa
import pytest
from dma_fakes import START

from services.dma_pipeline.src.ais_dma import pipeline
from services.dma_pipeline.src.ais_dma.io import exists, read_parquet, write_parquet
from services.dma_pipeline.src.ais_dma.layout import scores_key, vessel_hour_key
from services.dma_pipeline.src.ais_dma.ml import features, registry, scoring, sequence, training
from services.dma_pipeline.src.ais_dma.ml.zones import Split, ZoneConfig, load_zone

pytest.importorskip("sklearn")
pytest.importorskip("shap")
pytest.importorskip("torch")

ZONE = ZoneConfig(
    zone_id="test_zone",
    source="dma_aisdk",
    bbox=(0.0, 50.0, 20.0, 60.0),
    weather_sources=("era5", "marine"),
    train=Split(date(2025, 1, 1), date(2025, 1, 4)),
    validation=Split(date(2025, 1, 5), date(2025, 1, 6)),
    test=Split(date(2025, 1, 7), date(2025, 1, 7)),
    max_rows_per_day=500,
    alert_quantile=0.95,
    max_windows_per_day=40,
)


def _hours(day: date, n_vessels: int, rng: np.random.Generator, odd: bool = False) -> pa.Table:
    """Synthetic vessel-hours: every vessel present each hour; ``odd`` adds one outlier."""
    rows = []
    for mmsi in range(219000000, 219000000 + n_vessels):
        for hour in range(24):
            row = {name: float(rng.normal(10, 1)) for name in
                   features.AIS_FEATURES + features.WEATHER_FEATURES}  # fmt: skip
            hour_ts = datetime(day.year, day.month, day.day, hour, tzinfo=UTC)
            row.update(mmsi=mmsi, latitude_mean=55.0, longitude_mean=11.0, ship_type="Cargo",
                       length=150.0, weather_missing_rate=0.0, feature_set_version="1",
                       hour_ts=hour_ts)  # fmt: skip
            rows.append(row)
    if odd:  # unusual on every AIS feature at once (beyond the training range)
        rows[0].update({name: 60.0 for name in features.AIS_FEATURES})
    return pa.Table.from_pylist(rows, schema=features.VESSEL_HOUR_SCHEMA)


@pytest.fixture
def history(ctx):
    rng = np.random.default_rng(0)
    for k in range(7):
        day = date(2025, 1, 1) + timedelta(days=k)
        write_parquet(ctx.filesystem, vessel_hour_key(ctx.root, day), _hours(day, 6, rng))
    return ctx


@pytest.mark.parametrize("zone_id", ["danish_waters", "danish_waters_q1_2025"])
def test_zone_files_of_the_repository_are_valid(zone_id):
    zone = load_zone(zone_id)
    assert zone.zone_id == zone_id and zone.train.end < zone.validation.start < zone.test.start


def test_vessel_hours_aggregate_the_gold_rows_of_each_hour(ctx):
    pipeline.process_day(ctx, START)
    table = read_parquet(ctx.filesystem, vessel_hour_key(ctx.root, START))
    rows = {(r["mmsi"], r["hour_ts"].hour): r for r in table.to_pylist()}
    first = rows[(219000001, 0)]
    assert first["n_obs"] == 1 and first["wind_speed_mean"] == 5.0
    assert first["weather_missing_rate"] == 0.0 and first["feature_set_version"] == "1"
    assert rows[(219000001, 23)]["n_gaps"] == 1  # 00:20 -> 23:50 silence


def test_scoring_is_disabled_until_a_version_is_pinned(ctx):
    pipeline.process_day(ctx, START)
    assert ctx.manifest.get(START)["score_status"] == "disabled"
    assert not exists(ctx.filesystem, scores_key(ctx.root, START))


def test_iforest_is_versioned_immutable_and_scores_outliers_higher(history):
    metadata = training.train_iforest(history, ZONE, "v1")
    assert metadata.metrics["note"].startswith("no labels")
    assert set(metadata.metrics["shap_global"]) == set(training.feature_names(True))
    with pytest.raises(registry.ArtifactError, match="immutable"):
        training.train_iforest(history, ZONE, "v1")
    model = scoring.load_iforest(history.filesystem, history.root, "test_zone", "v1")
    odd = _hours(date(2025, 1, 8), 3, np.random.default_rng(5), odd=True)
    scores = scoring.score_day("test_zone", odd, None, model, None).to_pylist()
    assert scores[0]["iforest_score"] == max(r["iforest_score"] for r in scores)
    assert scores[0]["iforest_alert"]
    top = json.loads(scores[0]["iforest_top_features"])
    assert len(top) == 3 and all(item["feature"] in features.AIS_FEATURES for item in top)
    assert all(r["iforest_top_features"] is None for r in scores if not r["iforest_alert"])


def test_a_model_of_another_zone_or_a_tampered_artifact_is_refused(history):
    training.train_iforest(history, ZONE, "v1")
    with pytest.raises(registry.ArtifactError, match="no such model version"):
        scoring.load_iforest(history.filesystem, history.root, "other_zone", "v1")
    directory = registry.artifact_dir(history.root, "test_zone", "iforest", "v1")
    metadata, _ = registry.load(history.filesystem, history.root, "test_zone", "iforest", "v1")
    metadata.reference_outputs = [v + 1 for v in metadata.reference_outputs]
    metadata.version = "v2"
    registry.save(history.filesystem, history.root, metadata,
                  registry._read(history.filesystem, f"{directory}/model.joblib"))  # fmt: skip
    with pytest.raises(registry.ArtifactError, match="reference prediction"):
        scoring.load_iforest(history.filesystem, history.root, "test_zone", "v2")
    metadata.version, metadata.feature_set_version = "v3", "0"
    registry.save(history.filesystem, history.root, metadata, b"")
    with pytest.raises(registry.ArtifactError, match="feature set"):
        scoring.load_iforest(history.filesystem, history.root, "test_zone", "v3")


@pytest.mark.parametrize("arch", sequence.ARCHITECTURES)
def test_sequence_model_compares_weather_fusion_and_reloads_identically(history, arch):
    metadata = training.train_sequence(history, ZONE, f"s-{arch}", arch=arch, window=6, epochs=1)
    assert {"ais_weather", "ais_only", "test_alert_jaccard"} <= set(metadata.metrics)
    model = scoring.load_sequence(history.filesystem, history.root, "test_zone", f"s-{arch}")
    day = date(2025, 1, 7)
    today = read_parquet(history.filesystem, vessel_hour_key(history.root, day))
    previous = read_parquet(history.filesystem, vessel_hour_key(history.root, day - timedelta(1)))
    scores = scoring.score_day("test_zone", today, previous, None, model)
    assert scores.num_rows == today.num_rows
    assert all(s is not None for s in scores["sequence_score"].to_pylist())


def test_window_never_uses_hours_after_the_scored_one():
    table = _hours(date(2025, 1, 1), 1, np.random.default_rng(0))
    names = features.AIS_FEATURES
    end = datetime(2025, 1, 1, 5, tzinfo=UTC)
    values, masks, keys = sequence.build_windows(table, names, 6, [end])
    assert keys == [(219000000, end)] and masks.tolist() == [[1.0] * 6]
    early = datetime(2025, 1, 1, 2, tzinfo=UTC)
    values, masks, _ = sequence.build_windows(table, names, 6, [early])
    assert masks.tolist() == [[0, 0, 0, 1, 1, 1]] and np.isnan(values[0, 0]).all()


def test_pinned_versions_score_the_day_and_load_per_vessel_summaries(ctx, history):
    training.train_iforest(history, ZONE, "v1")
    ctx.settings = replace(ctx.settings, model_zone="test_zone", iforest_version="v1")
    ctx.settings = replace(ctx.settings, start_date=START)
    pipeline.process_day(ctx, START)
    row = ctx.manifest.get(START)
    assert row["score_status"] == "ok" and row["model_versions"].startswith("iforest=v1")
    import sqlalchemy as sa

    with ctx.engine.connect() as conn:
        count = conn.execute(sa.text("select count(*) from vessel_scores_day")).scalar()
    assert count == 2
    assert pipeline.rescore(ctx, START, START)["done"] == [START]


def test_training_is_logged_and_registered_in_mlflow(history, tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    uri = f"sqlite:///{tmp_path / 'mlflow.db'}"
    monkeypatch.setenv("MLFLOW_TRACKING_URI", uri)
    monkeypatch.chdir(tmp_path)  # local artifact root of the sqlite store
    metadata = training.train_iforest(history, ZONE, "v1")
    client = mlflow.MlflowClient(tracking_uri=uri)
    (version,) = client.search_model_versions("name='test_zone-iforest'")
    assert version.tags["pipeline_version"] == "v1"
    run = client.get_run(version.run_id)
    assert run.data.params["zone_id"] == "test_zone"
    assert run.data.metrics["stability_spearman_val"] == pytest.approx(
        metadata.metrics["stability_spearman_val"]
    )


def test_mlflow_is_skipped_without_a_tracking_uri(monkeypatch):
    from services.dma_pipeline.src.ais_dma.ml import tracking

    monkeypatch.delenv("MLFLOW_TRACKING_URI", raising=False)
    assert tracking.log_version(None, b"") is None  # type: ignore[arg-type]


def test_sequence_windows_are_capped_per_day(history):
    names = training.feature_names(True)
    split = Split(date(2025, 1, 2), date(2025, 1, 3))
    values, masks = training.load_windows(history, ZONE, split, names, window=6, seed=0)
    assert values.shape == (2 * ZONE.max_windows_per_day, 6, len(names))
