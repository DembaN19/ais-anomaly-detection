from datetime import timedelta

import httpx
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
