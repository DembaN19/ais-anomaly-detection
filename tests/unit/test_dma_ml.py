import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pyarrow as pa
import pytest
from dma_fakes import START

from services.dma_pipeline.src.ais_dma import pipeline
from services.dma_pipeline.src.ais_dma.io import exists, read_parquet, write_parquet
from services.dma_pipeline.src.ais_dma.layout import scores_key, vessel_hour_key
from services.dma_pipeline.src.ais_dma.ml import (
    cleaning,
    features,
    registry,
    scoring,
    sequence,
    training,
    weather_context,
)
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
            row["quality_flag_rate"] = 0.0  # a share of flagged positions: clean hours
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
    assert set(metadata.metrics["shap_global"]) == set(features.AIS_FEATURES)
    assert metadata.feature_names == features.AIS_FEATURES
    assert set(metadata.params["weather_thresholds"]) == set(weather_context.SEVERITY_FEATURES)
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


def _swap_model_file(history: Any, content: bytes) -> None:
    """Replace the stored forest file, as an attacker with write access to the store would."""
    directory = registry.artifact_dir(history.root, "test_zone", "iforest", "v1")
    with history.filesystem.open_output_stream(f"{directory}/model.joblib") as sink:
        sink.write(content)


@pytest.mark.parametrize(
    ("tamper", "pinned", "required", "error"),
    [
        (True, None, False, "differs from the recorded"),
        (False, "0" * 64, False, "differs from the pinned"),
        (False, None, True, "no pinned SHA-256"),
    ],
    ids=["file-replaced", "wrong-pin", "pin-required"],
)
def test_a_model_file_is_checked_before_it_is_deserialised(
    history, tamper: bool, pinned: str | None, required: bool, error: str
) -> None:
    # Given a trained forest, its file possibly replaced in the store (e.g. a pickle payload)
    training.train_iforest(history, ZONE, "v1")
    if tamper:
        _swap_model_file(history, b"cos\nsystem\n(S'echo pwned'\ntR.")
    # When it is loaded with or without a pinned digest
    # Then it is refused before joblib ever reads it
    with pytest.raises(registry.ArtifactError, match=error):
        scoring.load_iforest(history.filesystem, history.root, "test_zone", "v1", pinned, required)


def test_a_model_loads_when_its_pinned_digest_matches(history):
    # Given a trained forest and the digest printed by `cli models`
    training.train_iforest(history, ZONE, "v1")
    metadata, content = registry.load(
        history.filesystem, history.root, "test_zone", "iforest", "v1"
    )
    # When it is loaded with that digest required
    model = scoring.load_iforest(
        history.filesystem, history.root, "test_zone", "v1", registry.digest(content), True
    )
    # Then it is the recorded one
    assert metadata.model_sha256 == registry.digest(content) and model.metadata.version == "v1"


@pytest.mark.parametrize("arch", sequence.ARCHITECTURES)
def test_sequence_model_learns_the_ais_behaviour_and_reloads_identically(history, arch):
    metadata = training.train_sequence(history, ZONE, f"s-{arch}", arch=arch, window=6, epochs=1)
    assert metadata.feature_names == features.AIS_FEATURES
    assert metadata.params["targets"] == features.AIS_FEATURES
    assert set(metadata.params["weather_thresholds"]) == set(weather_context.SEVERITY_FEATURES)
    assert metadata.metrics["test_alert_rate"] is not None
    model = scoring.load_sequence(history.filesystem, history.root, "test_zone", f"s-{arch}")
    day = date(2025, 1, 7)
    today = read_parquet(history.filesystem, vessel_hour_key(history.root, day))
    previous = read_parquet(history.filesystem, vessel_hour_key(history.root, day - timedelta(1)))
    scores = scoring.score_day("test_zone", today, previous, None, model)
    assert scores.num_rows == today.num_rows
    assert all(s is not None for s in scores["sequence_score"].to_pylist())


@pytest.mark.parametrize("arch", ["lstm", "attention"])
def test_scoring_in_chunks_gives_the_scores_of_one_pass(history, arch):
    # Given a trained sequence model and the windows of one day
    metadata = training.train_sequence(history, ZONE, f"c-{arch}", arch=arch, window=6, epochs=1)
    model = scoring.load_sequence(history.filesystem, history.root, "test_zone", f"c-{arch}")
    today = read_parquet(history.filesystem, vessel_hour_key(history.root, date(2025, 1, 7)))
    values, masks, _ = sequence.build_windows(today, metadata.feature_names, 6)
    # When the windows go through the network 7 at a time instead of all at once
    whole, _ = model.model.errors(values, masks, chunk=len(values))
    chunked, _ = model.model.errors(values, masks, chunk=7)
    # Then the errors are the same
    np.testing.assert_allclose(chunked, whole, rtol=1e-5, atol=1e-6)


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


def test_drawn_window_ends_get_the_same_windows_as_building_them_all():
    # Given two days of vessel-hours
    rng = np.random.default_rng(0)
    table = pa.concat_tables([_hours(date(2025, 1, 1), 3, rng), _hours(date(2025, 1, 2), 3, rng)])
    names = features.AIS_FEATURES
    every, every_masks, keys = sequence.build_windows(table, names, 6)
    # When only some window ends are asked
    drawn = {keys[3], keys[40], keys[100]}
    values, masks, got = sequence.build_windows(table, names, 6, ends=drawn)
    # Then they are built exactly as when every window is built
    index = [keys.index(k) for k in got]
    assert set(got) == drawn
    np.testing.assert_array_equal(values, every[index])
    np.testing.assert_array_equal(masks, every_masks[index])


def test_training_matrix_has_the_sampled_rows_of_the_period_and_their_keys(history):
    # Given the model inputs with weather
    names = training.feature_names(True)
    # When a period is loaded for training
    x, keys = training.load_matrix(history, ZONE, ZONE.train, seed=0, names=names)
    # Then each sampled row is a matrix row, and the keys follow the same order
    assert x.shape == (4 * 6 * 24, len(names))  # 4 train days, 6 vessels, 24 hours
    assert keys.column_names == ["mmsi", "hour_ts"] and keys.num_rows == len(x)


def test_training_reads_only_the_keys_inputs_and_position(history):
    names = training.feature_names(False)
    day = training.read_day(history, ZONE, date(2025, 1, 1), training.model_columns(names))
    assert day.column_names == ["mmsi", "hour_ts", *names, "latitude_mean", "longitude_mean"]


def test_to_matrix_keeps_the_column_order_and_turns_nulls_into_nan():
    table = pa.table({"a": [1.0, None], "b": pa.array([3, 4], pa.int64())})
    matrix = features.to_matrix(table, ["b", "a"])
    assert matrix.dtype == np.float64
    np.testing.assert_array_equal(matrix, [[3.0, 1.0], [4.0, np.nan]])


def test_sequence_model_reconstructs_the_ais_features_only_with_weather_as_context():
    # Given windows of AIS + weather inputs
    table = _hours(date(2025, 1, 1), 3, np.random.default_rng(0))
    names = training.feature_names(True)
    values, masks, _ = sequence.build_windows(table, names, 6)
    # When the model is trained with the AIS features as targets
    model = sequence.fit(values, masks, names, "lstm", epochs=1, targets=features.AIS_FEATURES)
    # Then it reads every input but reconstructs (and scores) the AIS behaviour only
    assert model.module.head.out_features == len(features.AIS_FEATURES)
    calm = model.score(values, masks)
    storm = values.copy()
    storm[:, :, [names.index(n) for n in features.WEATHER_FEATURES]] += 50.0
    assert np.all(np.isfinite(model.score(storm, masks))) and calm.shape == (len(values),)
    reloaded = sequence.loads(sequence.dumps(model), "lstm", names, 6, model.hidden,
                              features.AIS_FEATURES)  # fmt: skip
    np.testing.assert_allclose(reloaded.score(values, masks), calm, rtol=1e-5)


def test_sequence_training_stops_early_and_keeps_the_best_weights():
    table = _hours(date(2025, 1, 1), 3, np.random.default_rng(0))
    values, masks, _ = sequence.build_windows(table, features.AIS_FEATURES, 6)
    model = sequence.fit(values, masks, features.AIS_FEATURES, "lstm", epochs=30, lr=1e-2,
                         early_stopping=(values[:10], masks[:10]), patience=1)  # fmt: skip
    assert 1 <= model.epochs_run < 30


def _explanation(feature: str) -> str:
    return json.dumps([{"feature": feature, "value": 1.0, "contribution": 0.5}])


@pytest.mark.parametrize(
    ("alert", "feature", "is_rough", "expected"),
    [
        (True, "course_change_max_deg", True, True),  # manoeuvre in a storm: explicable
        (True, "course_change_max_deg", False, False),  # same manoeuvre in calm weather
        (True, "n_gaps", True, False),  # a gap is not a weather avoidance
        (False, None, True, None),  # not an alert
    ],
)
def test_an_alert_led_by_a_manoeuvre_in_rough_weather_is_explained(
    alert, feature, is_rough, expected
):
    text = _explanation(feature) if feature else None
    result = weather_context.explained(np.array([alert]), [text], np.array([is_rough]))
    assert result == [expected]


def test_rough_weather_is_relative_to_the_training_thresholds():
    x = np.column_stack([np.arange(100.0)] * len(weather_context.SEVERITY_FEATURES))
    limits = weather_context.thresholds(x)
    assert limits["wind_gusts_max"] == pytest.approx(94.05)
    table = pa.table({"wind_gusts_max": [10.0, 99.0, None], "wave_height_mean": [1.0, 2.0, 3.0]})
    assert weather_context.rough(table, limits).tolist() == [False, True, False]


def test_sequence_alerts_are_explained_and_crossed_with_the_weather(history):
    # Given a sequence model and a day with an unusual vessel-hour
    training.train_sequence(history, ZONE, "s1", window=6, epochs=1)
    model = scoring.load_sequence(history.filesystem, history.root, "test_zone", "s1")
    odd = _hours(date(2025, 1, 8), 3, np.random.default_rng(5), odd=True)
    # When the day is scored
    scores = scoring.score_day("test_zone", odd, None, None, model)
    rows = scores.to_pylist()
    # Then each alert names the features it reconstructs worst, and is crossed with the weather
    alerts = [r for r in rows if r["sequence_alert"]]
    assert alerts and rows[0]["sequence_alert"]
    first = json.loads(rows[0]["sequence_top_features"])
    assert len(first) == 3 and first[0]["feature"] in features.AIS_FEATURES
    assert first[0]["error"] >= first[1]["error"] >= first[2]["error"]
    assert all(r["rough_weather"] is not None for r in rows)
    assert all((r["sequence_top_features"] is None) == (not r["sequence_alert"]) for r in rows)
    assert all((r["sequence_weather_explained"] is None) == (not r["sequence_alert"])
               for r in rows)  # fmt: skip
    summary = scoring.vessel_day_scores(scores).to_pylist()
    assert all(r["sequence_weather_explained_hours"] <= r["sequence_alert_hours"]
               for r in summary)  # fmt: skip


def test_vessel_summary_reads_score_files_written_before_the_sequence_explanation():
    old = pa.table({f.name: pa.nulls(1, f.type) for f in scoring.SCORE_SCHEMA
                    if not f.name.startswith("sequence_top")
                    and f.name != "sequence_weather_explained"})  # fmt: skip
    old = old.set_column(0, "mmsi", pa.array([1], pa.int64()))
    (row,) = scoring.vessel_day_scores(old).to_pylist()
    assert row["sequence_weather_explained_hours"] == 0


def _score_hour(hour: int, **values) -> dict:
    """One scored hour of vessel 1, no alert unless given."""
    row = {f.name: None for f in scoring.SCORE_SCHEMA}
    row.update(mmsi=1, zone_id="z", hour_ts=datetime(2025, 1, 8, hour, tzinfo=UTC),
               iforest_alert=False, sequence_alert=False)  # fmt: skip
    row.update(values)
    return row


def test_vessel_summary_counts_the_rough_hours_and_keeps_the_worst_weather_met():
    # Given three hours of one vessel, two in rough weather, the third with no weather known
    hours = [
        _score_hour(0, rough_weather=True, wind_gusts_max=18.0, wave_height_mean=2.5),
        _score_hour(1, rough_weather=True, wind_gusts_max=22.5, wave_height_mean=1.0),
        _score_hour(2),
    ]
    # When the day is summarised
    table = pa.Table.from_pylist(hours, schema=scoring.SCORE_SCHEMA)
    (row,) = scoring.vessel_day_scores(table).to_pylist()
    # Then the rough hours are counted and the worst gusts and waves are kept
    assert (row["rough_weather_hours"], row["wind_gusts_max_ms"], row["wave_height_max_m"]) == (
        2,
        22.5,
        2.5,
    )


def test_vessel_summary_keeps_the_explanation_of_the_worst_sequence_hour():
    # Given two sequence alerts, the second worse and explained by the weather
    hours = [
        _score_hour(0, sequence_score=0.6, sequence_alert=True, sequence_top_features="a",
                    sequence_weather_explained=False),
        _score_hour(1, sequence_score=0.9, sequence_alert=True, sequence_top_features="b",
                    sequence_weather_explained=True),
    ]  # fmt: skip
    # When the day is summarised
    table = pa.Table.from_pylist(hours, schema=scoring.SCORE_SCHEMA)
    (row,) = scoring.vessel_day_scores(table).to_pylist()
    # Then the worst hour's explanation is kept and one of two alert hours is weather-explained
    assert row["sequence_top_features"] == "b" and row["sequence_max_score"] == 0.9
    assert (row["sequence_alert_hours"], row["sequence_weather_explained_hours"]) == (2, 1)


def test_vessel_summary_leaves_the_weather_unknown_for_score_files_without_it():
    # Given a score file written before the weather was copied into the scores
    hours = [_score_hour(0)]
    later = ("rough_weather", "wind_gusts_max", "wave_height_mean")
    old_schema = pa.schema([f for f in scoring.SCORE_SCHEMA if f.name not in later])
    old = pa.Table.from_pylist(hours, schema=old_schema)
    # When the day is summarised
    (row,) = scoring.vessel_day_scores(old).to_pylist()
    # Then the weather it met is unknown, not zero
    assert row["rough_weather_hours"] is None and row["wind_gusts_max_ms"] is None


def test_scores_mark_the_alerts_the_weather_explains(history):
    training.train_iforest(history, ZONE, "v1")
    model = scoring.load_iforest(history.filesystem, history.root, "test_zone", "v1")
    odd = _hours(date(2025, 1, 8), 3, np.random.default_rng(5), odd=True)
    scores = scoring.score_day("test_zone", odd, None, model, None)
    rows = scores.to_pylist()
    assert all(r["rough_weather"] is not None for r in rows)
    assert all((r["iforest_weather_explained"] is None) == (not r["iforest_alert"]) for r in rows)
    assert [r["wind_gusts_max"] for r in rows] == odd["wind_gusts_max"].to_pylist()
    summary = scoring.vessel_day_scores(scores).to_pylist()
    assert all(r["iforest_weather_explained_hours"] <= r["iforest_alert_hours"] for r in summary)


def _flag_first_day(ctx: Any) -> None:
    """Mark every hour of the first training day as mostly flagged (AIS quality problems)."""
    day = date(2025, 1, 1)
    table = read_parquet(ctx.filesystem, vessel_hour_key(ctx.root, day))
    column = table.schema.get_field_index("quality_flag_rate")
    flagged = table.set_column(column, "quality_flag_rate", pa.array([1.0] * table.num_rows))
    write_parquet(ctx.filesystem, vessel_hour_key(ctx.root, day), flagged)


def test_models_learn_from_cleaned_hours_and_record_it(history):
    # Given a training day whose hours are mostly flagged
    _flag_first_day(history)
    # When both models are trained (the sequence one as a denoising autoencoder)
    forest = training.train_iforest(history, ZONE, "clean-f")
    network = training.train_sequence(history, ZONE, "clean-s", window=6, epochs=1, noise=0.1)
    # Then the flagged hours were left out, and the cleaning and the noise are recorded
    assert forest.params["cleaning"] == cleaning.CLEANING_VERSION
    assert 0 < forest.metrics["cleaning"]["excluded_share"] < 1
    assert network.params["noise"] == 0.1 and network.params["cleaning"] == "1"
    assert network.metrics["cleaning"]["rows_kept"] < network.metrics["cleaning"]["rows_read"]
    # And the stored models reload against their (corrected) reference inputs
    scoring.load_iforest(history.filesystem, history.root, "test_zone", "clean-f")
    scoring.load_sequence(history.filesystem, history.root, "test_zone", "clean-s")
