from datetime import date, timedelta

import httpx
import pyarrow as pa
import pytest
import sqlalchemy as sa
from dma_fakes import START
from test_dma_sanctions import _lists

from services.dma_pipeline.src.ais_dma import pipeline, risk, sanctions_job, serving


def _prepare(ctx):
    pipeline.backfill(ctx, START, START + timedelta(days=1))
    ctx.http = httpx.Client(transport=httpx.MockTransport(_lists))
    sanctions_job.refresh_referentials(ctx)
    sanctions_job.match_latest(ctx)
    return START + timedelta(days=1)


def _profile(ctx, mmsi):
    with ctx.engine.connect() as conn:
        return dict(
            conn.execute(sa.text("select * from vessel_risk_profile where mmsi = :m"), {"m": mmsi})
            .mappings()
            .one()
        )


def test_profile_keeps_each_dimension_in_its_own_column(ctx):
    end = _prepare(ctx)
    counts = risk.refresh(ctx.engine, end, window_days=2)
    assert counts["vessel_risk_profile"] == 2 and counts["kpi_daily"] == 2
    sanctioned = _profile(ctx, 219000002)  # broadcasts the IMO of a UK-designated ship
    assert sanctioned["sanction_matches"] == 1 and sanctioned["russia_regime_designation"]
    assert sanctioned["sanction_authorities"].startswith("United Kingdom")
    assert sanctioned["matches_pending_review"] == 1 and sanctioned["anomaly_iforest_max"] is None
    other = _profile(ctx, 219000001)  # IMO of a port-state detention, not a sanction
    assert other["sanction_matches"] == 0 and other["port_state_detentions"] == 1
    assert other["dark_events"] == 2 and other["days_observed"] == 2  # 23 h 30 silence a day


def test_a_rejected_match_no_longer_counts(ctx):
    end = _prepare(ctx)
    with ctx.engine.connect() as conn:
        match_id = conn.execute(
            sa.text("select match_id from sanctions_matches where mmsi = 219000002")
        ).scalar_one()
    serving.record_review(ctx.engine, match_id, "rejected", "analyst", "other hull")
    risk.refresh(ctx.engine, end, window_days=2)
    profile = _profile(ctx, 219000002)
    assert profile["sanction_matches"] == 0 and profile["matches_rejected"] == 1
    assert not profile["russia_regime_designation"]


def test_kpis_have_denominators_and_natures_stay_apart(ctx):
    end = _prepare(ctx)
    risk.refresh(ctx.engine, end, window_days=2)
    with ctx.engine.connect() as conn:
        daily = conn.execute(sa.text("select * from kpi_daily order by day")).mappings().all()
        natures = conn.execute(
            sa.text("select nature, vessels, vessels_russia_regime, fleet_size from kpi_sanctions")
        ).all()
    assert daily[0]["vessels_observed"] == 2 and daily[0]["share_with_dark_event"] == 0.5
    assert daily[1]["dark_events"] == 2 and daily[0]["share_with_ml_alert"] is None
    assert sorted(natures) == [("port_state_detention", 1, 0, 2), ("sanction", 1, 1, 2)]
    risk.refresh(ctx.engine, end, window_days=1)  # a shorter refresh keeps older days
    with ctx.engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from kpi_daily")).scalar() == 2


DAY = date(2026, 11, 2)


def _inputs(scores: list[dict]) -> dict[str, list[dict]]:
    """Risk inputs with only daily scores (and the vessels observed those days)."""
    empty = {name: [] for name in ("dark_events", "sts_candidates", "identity_events",
                                   "sanctions_matches", "match_reviews")}  # fmt: skip
    observed = [{"mmsi": r["mmsi"], "day": r["day"], "n_jumps": 0,
                 "max_calculated_speed_kn": None} for r in scores]  # fmt: skip
    return empty | {"vessel_scores_day": scores, "gold_vessel_day": observed}


def _scores(mmsi: int, day: date, **values) -> dict:
    row = {
        "mmsi": mmsi,
        "day": day,
        "iforest_max_score": None,
        "iforest_alert_hours": 0,
        "iforest_top_features": None,
        "sequence_max_score": None,
        "sequence_alert_hours": 0,
    }
    row.update(values)
    return row  # fmt: skip


def test_profile_sums_the_weather_explained_hours_and_keeps_the_worst_weather_met():
    # Given two days of one vessel: 4 forest alerts (3 explained), 2 sequence alerts (1 explained)
    scores = [
        _scores(1, DAY, iforest_max_score=0.6, iforest_alert_hours=3,
                iforest_weather_explained_hours=3, sequence_max_score=0.9, sequence_alert_hours=2,
                sequence_top_features="worst", sequence_weather_explained_hours=1,
                rough_weather_hours=10, wind_gusts_max_ms=24.0, wave_height_max_m=3.0),
        _scores(1, DAY + timedelta(days=1), iforest_max_score=0.7, iforest_alert_hours=1,
                iforest_weather_explained_hours=0, sequence_max_score=0.5,
                sequence_top_features="milder", rough_weather_hours=2, wind_gusts_max_ms=12.0,
                wave_height_max_m=3.5),
    ]  # fmt: skip
    # When the profile is built
    (p,) = risk.build_profiles(_inputs(scores), DAY, DAY + timedelta(days=1)).to_pylist()
    # Then explained hours add up, the worst sequence hour keeps its explanation
    assert p["anomaly_iforest_alert_hours"] == 4
    assert p["anomaly_iforest_weather_explained_hours"] == 3
    assert p["anomaly_sequence_alert_hours"] == 2
    assert p["anomaly_sequence_weather_explained_hours"] == 1
    assert p["anomaly_sequence_top_features"] == "worst"
    # And the weather met is summed (rough hours) or maximised (gusts, waves)
    weather = (p["rough_weather_hours"], p["wind_gusts_max_ms"], p["wave_height_max_m"])
    assert weather == (12, 24.0, 3.5)


def test_profile_reads_scores_loaded_before_the_weather_context():
    # Given a day of scores without the weather columns
    scores = [_scores(1, DAY, iforest_max_score=0.6, iforest_alert_hours=2)]
    # When the profile is built
    (p,) = risk.build_profiles(_inputs(scores), DAY, DAY).to_pylist()
    # Then no alert is explained and the weather met is unknown
    assert p["anomaly_iforest_weather_explained_hours"] == 0 and p["wind_gusts_max_ms"] is None


def _top(feature: str) -> str:
    return f'[{{"feature": "{feature}", "value": 1.0, "error": 0.9}}]'


@pytest.mark.parametrize(
    ("forest", "sequence", "expected"),
    [
        (_top("quality_flag_rate"), _top("quality_flag_rate"), True),
        (None, _top("quality_flag_rate"), True),
        (_top("sog_max"), _top("quality_flag_rate"), False),
        (None, _top("heading_cog_diff_mean"), False),
        (None, None, False),
    ],
    ids=["both-quality", "sequence-only-quality", "forest-behaviour", "behaviour", "no-alert"],
)
def test_alerts_led_by_the_ais_data_quality_are_set_apart(
    forest: str | None, sequence: str | None, expected: bool
) -> None:
    # Given a vessel-day where each model alerts when it has an explanation
    scores = [
        _scores(1, DAY, iforest_max_score=0.7, iforest_alert_hours=int(forest is not None),
                iforest_top_features=forest, sequence_max_score=0.1,
                sequence_alert_hours=24 * int(sequence is not None),
                sequence_top_features=sequence)
    ]  # fmt: skip
    # When the profile is built
    (p,) = risk.build_profiles(_inputs(scores), DAY, DAY).to_pylist()
    # Then the vessel is a data-quality case only if every alerting model is led by quality
    assert p["ais_quality_driven"] is expected
    # And its alerts are still counted
    assert p["anomaly_sequence_alert_hours"] == 24 * int(sequence is not None)


@pytest.mark.parametrize(
    ("forest", "explained", "unexplained_vessels"),
    [(3, 3, 0), (3, 1, 1), (0, 0, 0)],
    ids=["all-explained", "partly-explained", "no-alert"],
)
def test_daily_kpis_count_the_alerts_the_weather_does_not_explain(
    forest: int, explained: int, unexplained_vessels: int
) -> None:
    # Given one vessel-day with forest alerts, some explained by the weather
    scores = [
        _scores(1, DAY, iforest_alert_hours=forest, iforest_weather_explained_hours=explained)
    ]
    # When the daily KPIs are computed
    (row,) = risk.kpi_daily(_inputs(scores), DAY, DAY).to_pylist()
    # Then the alert hours, those explained, and the vessels left unexplained are counted
    assert (row["ml_alert_hours"], row["ml_alert_hours_weather_explained"]) == (forest, explained)
    assert row["vessels_with_unexplained_ml_alert"] == unexplained_vessels


def test_replacing_a_table_adds_the_columns_of_a_newer_version():
    # Given a table stored with one column
    engine = sa.create_engine("sqlite://")
    serving.replace_table(engine, "t", pa.table({"k": [1]}), "k")
    # When it is replaced by content with a new column
    serving.replace_table(engine, "t", pa.table({"k": [2], "added": ["x"]}), "k")
    # Then the new column is stored
    with engine.connect() as conn:
        assert conn.execute(sa.text("select k, added from t")).all() == [(2, "x")]
