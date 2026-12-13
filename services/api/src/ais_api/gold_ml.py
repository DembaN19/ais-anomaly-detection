"""Read-only endpoints of the Gold ML outputs (schema ``ml``), for the "Gold ML" tab.

Every answer keeps the dimensions apart (ML anomaly, behavioural indicators, documentary
matches by nature, review status) and carries its denominators: the API never merges them
into a verdict, and never says that a vessel is illicit.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from .analytics import fetch_analytics

SCHEMA = "ml"
GOLD_ML_UNAVAILABLE = "Gold ML pas encore calculé : lancer le pipeline DMA (runbook gold-ml-dma)"

# Sort keys of the vessel list -> SQL expression (whitelist: never interpolate user input).
VESSEL_ORDERS = {
    # Alert hours the rough weather does not explain (columns absent before the weather context
    # read as zero), then the forest score.
    "unexplained": (
        "anomaly_iforest_alert_hours + anomaly_sequence_alert_hours"
        " - coalesce(anomaly_iforest_weather_explained_hours, 0)"
        " - coalesce(anomaly_sequence_weather_explained_hours, 0) desc,"
        " coalesce(anomaly_iforest_max, -1) desc"
    ),
    "anomaly": "coalesce(anomaly_iforest_max, -1) desc",
    "sequence": "coalesce(anomaly_sequence_max, -1) desc",
    "dark": "dark_hours_total desc",
    "sts": "sts_candidates desc",
    "identity": "identity_events desc",
    "sanction": "sanction_matches desc, coalesce(sanction_best_confidence, 0) desc",
}

# Vessel categories: alerts led by the AIS data quality (e.g. every message flagged invalid) are
# listed apart from the behavioural ones, never dropped. Profiles built before have none.
QUALITY = "coalesce(ais_quality_driven, false)"
VESSEL_CATEGORIES = {
    "behaviour": f"not {QUALITY}",
    "ais_quality": QUALITY,
    "all": "true",
}
FLAGGED = (
    "anomaly_iforest_alert_hours + anomaly_sequence_alert_hours + dark_events "
    "+ sts_candidates + identity_events + sanction_matches + third_party_flags > 0"
)
CATEGORY_COUNTS_SQL = f"""
select count(*) filter (where not {QUALITY}) as behaviour,
       count(*) filter (where {QUALITY}) as ais_quality
from {{s}}.vessel_risk_profile where {FLAGGED}
"""

STATUS_SQL = """
select count(*) as days_total,
       count(*) filter (where load_status = 'ok') as days_complete,
       count(*) filter (where weather_status = 'partial') as days_weather_partial,
       count(*) filter (where score_status = 'ok') as days_scored,
       min(day) as first_day,
       max(day) filter (where load_status = 'ok') as last_complete_day,
       max(model_versions) filter (where score_status = 'ok') as model_versions
from {s}.dma_ingestion_manifest
"""
# :days is cast: asyncpg would type it as a date, and date - date is an integer.
KPI_DAILY_SQL = """
select * from {s}.kpi_daily where day > current_date - cast(:days as integer) order by day
"""
KPI_SANCTIONS_SQL = "select * from {s}.kpi_sanctions order by nature, review_status, match_method"
VESSEL_SQL = "select * from {s}.vessel_risk_profile where mmsi = :mmsi"
MATCHES_SQL = """
select m.*, coalesce(r.status, 'pending') as review_status, r.comment as review_comment,
       r.decided_at as reviewed_at
from {s}.sanctions_matches m
left join lateral (
    select status, comment, decided_at from {s}.match_reviews
    where match_id = m.match_id order by decided_at desc, review_id desc limit 1
) r on true
where m.mmsi = :mmsi
order by m.confidence desc
"""
DARK_SQL = """
select * from {s}.dark_events where mmsi = :mmsi and day > current_date - cast(:days as integer)
order by gap_start_ts desc limit 200
"""
STS_SQL = """
select * from {s}.sts_candidates where (mmsi_a = :mmsi or mmsi_b = :mmsi)
  and day > current_date - cast(:days as integer) order by start_ts desc limit 200
"""
IDENTITY_SQL = """
select * from {s}.identity_events where mmsi = :mmsi and day > current_date - cast(:days as integer)
order by day desc limit 200
"""
SCORES_SQL = """
select * from {s}.vessel_scores_day
where mmsi = :mmsi and day > current_date - cast(:days as integer)
order by day
"""


def _vessels_sql(order: str, flagged_only: bool, category: str = "all") -> str:
    """Vessel list query for a whitelisted order and category."""
    where = [VESSEL_CATEGORIES[category]] + ([FLAGGED] if flagged_only else [])
    return (
        f"select * from {{s}}.vessel_risk_profile where {' and '.join(where)} "
        f"order by {VESSEL_ORDERS[order]}, mmsi limit :limit offset :offset"
    )


def build_gold_ml_router(get_session: Callable[[], AsyncIterator[AsyncSession]]) -> APIRouter:
    """Build the router mounted under /api/v1/ml.

    Args:
        get_session: Dependency yielding a database session.

    Returns:
        The router.
    """
    router = APIRouter(prefix="/api/v1/ml", tags=["gold-ml"])

    async def fetch(session: AsyncSession, sql: str, params: dict[str, Any]) -> list[dict]:
        try:
            return await fetch_analytics(session, SCHEMA, sql, params)
        except HTTPException as exc:
            if exc.status_code == 503:
                raise HTTPException(status_code=503, detail=GOLD_ML_UNAVAILABLE) from exc
            raise

    async def optional(session: AsyncSession, sql: str, params: dict[str, Any]) -> list[dict]:
        """Evidence section: empty when its table does not exist yet (e.g. no model pinned)."""
        try:
            return await fetch(session, sql, params)
        except HTTPException as exc:
            if exc.status_code == 503:
                return []
            raise

    @router.get("/status")
    async def status(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        """Progress of the historical pipeline (days complete, scored, weather pending)."""
        rows = await fetch(session, STATUS_SQL, {})
        return rows[0] if rows else {}

    @router.get("/kpi/daily")
    async def kpi_daily(
        days: int = Query(30, ge=1, le=800), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Daily KPIs with their denominators."""
        return {"items": await fetch(session, KPI_DAILY_SQL, {"days": days})}

    @router.get("/kpi/sanctions")
    async def kpi_sanctions(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        """Matches per nature, review status and method (natures never summed)."""
        return {"items": await fetch(session, KPI_SANCTIONS_SQL, {})}

    @router.get("/vessels")
    async def vessels(
        order: str = Query("anomaly", pattern="^(" + "|".join(VESSEL_ORDERS) + ")$"),
        flagged_only: bool = True,
        category: str = Query("all", pattern="^(" + "|".join(VESSEL_CATEGORIES) + ")$"),
        limit: int = Query(100, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Per-vessel profiles (separate dimensions), sorted by one dimension.

        ``category`` keeps the behavioural alerts or those led by the AIS data quality; the
        answer counts the flagged vessels of each category.
        """
        sql = _vessels_sql(order, flagged_only, category)
        items = await fetch(session, sql, {"limit": limit, "offset": offset})
        counts = await fetch(session, CATEGORY_COUNTS_SQL, {})
        return {
            "items": items,
            "order": order,
            "category": category,
            "counts": counts[0] if counts else {},
            "limit": limit,
            "offset": offset,
        }

    @router.get("/vessels/{mmsi}")
    async def vessel(
        mmsi: int,
        days: int = Query(30, ge=1, le=800),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Profile of one vessel with its evidence: matches, events and daily scores."""
        profile = await fetch(session, VESSEL_SQL, {"mmsi": mmsi})
        if not profile:
            raise HTTPException(status_code=404, detail="vessel not in the Gold ML profile")
        params = {"mmsi": mmsi, "days": days}
        return {
            "profile": profile[0],
            "matches": await optional(session, MATCHES_SQL, {"mmsi": mmsi}),
            "dark_events": await optional(session, DARK_SQL, params),
            "sts_candidates": await optional(session, STS_SQL, params),
            "identity_events": await optional(session, IDENTITY_SQL, params),
            "scores": await optional(session, SCORES_SQL, params),
        }

    return router
