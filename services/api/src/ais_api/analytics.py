"""Read-only endpoints over the dbt `analytics` schema (KPI_metier.md marts)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

ANALYTICS_UNAVAILABLE = (
    "Tables analytiques absentes : le DAG Airflow ais_transformations (dbt) n'a pas encore tourné."
)

# PostgreSQL error code of a missing table.
UNDEFINED_TABLE = "42P01"

RiskLevel = Literal["vert", "orange", "rouge"]
Activity = Literal["peche_inn", "narcotrafic", "sanctions"]


async def fetch_analytics(
    session: AsyncSession, schema: str, sql: str, params: dict[str, Any]
) -> list[dict[str, Any]]:
    """Run a query on the analytics schema.

    Args:
        session: Database session.
        schema: Schema holding the dbt marts (validated identifier).
        sql: Query, with `{s}` standing for the analytics schema.
        params: Bound parameters.

    Returns:
        Rows as dictionaries.

    Raises:
        HTTPException: 503 when the dbt tables do not exist yet.
    """
    try:
        result = await session.execute(text(sql.format(s=schema)), params)
    except ProgrammingError as exc:
        # Only a missing relation means "dbt has not run yet"; any other error is a bug and
        # must surface as such.
        if getattr(exc.orig, "sqlstate", None) != UNDEFINED_TABLE:
            raise
        raise HTTPException(status_code=503, detail=ANALYTICS_UNAVAILABLE) from exc
    return [dict(row._mapping) for row in result]


def build_router(get_session: Callable[[], AsyncIterator[AsyncSession]], schema: str) -> APIRouter:
    """Build the analytics router.

    Args:
        get_session: Dependency yielding a database session.
        schema: Schema holding the dbt marts (validated identifier).

    Returns:
        The router, mounted under /api/v1/analytics.
    """
    router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

    async def fetch(session: AsyncSession, sql: str, params: dict[str, Any]) -> list[dict]:
        return await fetch_analytics(session, schema, sql, params)

    @router.get("/dashboard")
    async def dashboard(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        """Synthèse du tableau de bord (mart_dashboard_kpis)."""
        rows = await fetch(session, "select * from {s}.mart_dashboard_kpis", {})
        return rows[0] if rows else {}

    @router.get("/anomalies")
    async def anomalies(
        hours: int = Query(24, ge=1, le=24 * 90),
        criterion: str | None = Query(None, pattern=r"^C\d{2}$"),
        mmsi: int | None = None,
        limit: int = Query(200, ge=1, le=2000),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Événements des critères C01–C15, les plus récents d'abord."""
        items = await fetch(
            session,
            ANOMALIES_SQL,
            {
                "hours": hours,
                "criterion": criterion,
                "mmsi": mmsi,
                "limit": limit,
            },
        )
        return {"items": items}

    @router.get("/kpi-events")
    async def kpi_events(
        hours: int = Query(168, ge=1, le=24 * 90),
        activity: Activity | None = None,
        kpi_id: str | None = Query(None, pattern=r"^KPI-[PDE]\d$"),
        mmsi: int | None = None,
        limit: int = Query(200, ge=1, le=2000),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Événements des KPI pêche INN / narcotrafic / sanctions."""
        items = await fetch(
            session,
            KPI_EVENTS_SQL,
            {
                "hours": hours,
                "activity": activity,
                "kpi_id": kpi_id,
                "mmsi": mmsi,
                "limit": limit,
            },
        )
        return {"items": items}

    @router.get("/risk-scores")
    async def risk_scores(
        levels: list[RiskLevel] = Query(["orange", "rouge"]),
        activity: Activity | None = None,
        limit: int = Query(100, ge=1, le=1000),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Navires par score de risque (P7 / D8 / E9), du plus élevé au plus faible."""
        items = await fetch(
            session,
            RISK_SQL,
            {
                "levels": list(levels),
                "activity": activity,
                "limit": limit,
            },
        )
        return {"items": items}

    @router.get("/traffic")
    async def traffic(
        hours: int = Query(24, ge=1, le=24 * 90), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Navires actifs et temps de présence par zone et par heure (S03)."""
        items = await fetch(session, TRAFFIC_SQL, {"hours": hours})
        return {"items": items}

    @router.get("/active-vessels")
    async def active_vessels(
        window: Literal["30min", "24h"] = "24h", session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Navires actifs par type, pavillon et état de mouvement (S01)."""
        items = await fetch(session, ACTIVE_SQL, {"window": window})
        return {"items": items}

    @router.get("/speed")
    async def speed(
        hours: int = Query(24, ge=1, le=24 * 90), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Vitesse moyenne, médiane et P95 des navires en mouvement (S02)."""
        items = await fetch(session, SPEED_SQL, {"hours": hours})
        return {"items": items}

    @router.get("/port-calls")
    async def port_calls(
        hours: int = Query(168, ge=1, le=24 * 90),
        limit: int = Query(200, ge=1, le=2000),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Escales détectées (S06)."""
        items = await fetch(session, PORT_CALLS_SQL, {"hours": hours, "limit": limit})
        return {"items": items}

    @router.get("/port-traffic")
    async def port_traffic(
        days: int = Query(7, ge=1, le=90), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Arrivées, départs et durée d'escale par port et par jour (S06)."""
        items = await fetch(session, PORT_TRAFFIC_SQL, {"days": days})
        return {"items": items}

    @router.get("/destinations")
    async def destinations(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        """Navires actifs par destination normalisée (S04)."""
        items = await fetch(session, DESTINATIONS_SQL, {})
        return {"items": items}

    @router.get("/eta")
    async def eta(
        limit: int = Query(200, ge=1, le=2000), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """ETA déclarées et calculées des navires actifs (S05)."""
        items = await fetch(session, ETA_SQL, {"limit": limit})
        return {"items": items}

    @router.get("/feed-quality")
    async def feed_quality(
        hours: int = Query(24, ge=1, le=24 * 90), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Qualité du flux par heure et par source (S07)."""
        items = await fetch(session, FEED_SQL, {"hours": hours})
        return {"items": items}

    @router.get("/vessels/{mmsi}")
    async def vessel(mmsi: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        """Profil d'un navire : référentiel, scores et dernières anomalies."""
        rows = await fetch(
            session, "select * from {s}.dim_vessel where mmsi = :mmsi", {"mmsi": mmsi}
        )
        if not rows:
            raise HTTPException(status_code=404, detail="vessel not found")
        scores = await fetch(session, VESSEL_SCORES_SQL, {"mmsi": mmsi})
        recent = await fetch(
            session,
            ANOMALIES_SQL,
            {
                "hours": 24 * 7,
                "criterion": None,
                "mmsi": mmsi,
                "limit": 20,
            },
        )
        return {"vessel": rows[0], "risk_scores": scores, "anomalies": recent}

    return router


# Optional filters are cast so asyncpg can type a NULL parameter.
ANOMALIES_SQL = """
select a.anomaly_id, a.criterion_id, a.criterion_label, a.mmsi, v.vessel_name, a.other_mmsi,
       a.started_at, a.ended_at, a.duration_minutes, a.latitude, a.longitude, a.zone_id, a.details
from {s}.fct_anomaly_events a
left join {s}.dim_vessel v on v.mmsi = a.mmsi
where a.started_at >= now() - make_interval(hours => :hours)
  and (cast(:criterion as text) is null or a.criterion_id = :criterion)
  and (cast(:mmsi as bigint) is null or a.mmsi = :mmsi or a.other_mmsi = :mmsi)
order by a.started_at desc
limit :limit
"""

KPI_EVENTS_SQL = """
select k.kpi_event_id, k.kpi_id, k.activity, k.mmsi, v.vessel_name, k.other_mmsi,
       k.started_at, k.ended_at, k.latitude, k.longitude, k.zone_id, k.source_criterion, k.details
from {s}.fct_kpi_events k
left join {s}.dim_vessel v on v.mmsi = k.mmsi
where k.started_at >= now() - make_interval(hours => :hours)
  and (cast(:activity as text) is null or k.activity = :activity)
  and (cast(:kpi_id as text) is null or k.kpi_id = :kpi_id)
  and (cast(:mmsi as bigint) is null or k.mmsi = :mmsi or k.other_mmsi = :mmsi)
order by k.started_at desc
limit :limit
"""

RISK_SQL = """
select r.mmsi, v.vessel_name, v.flag_country, v.vessel_type_group, r.activity, r.score_kpi_id,
       r.risk_score, r.risk_level, r.weighted_signal, r.coef_zone, r.coef_profil,
       r.kpi_events, r.contributing_kpis, v.last_latitude, v.last_longitude, v.last_observed_at
from {s}.mart_risk_scores r
left join {s}.dim_vessel v on v.mmsi = r.mmsi
where r.risk_level = any(:levels)
  and (cast(:activity as text) is null or r.activity = :activity)
order by r.risk_score desc, r.mmsi
limit :limit
"""

TRAFFIC_SQL = """
select observed_hour, zone_id, active_vessels, average_speed_knots, presence_hours
from {s}.fct_zone_traffic
where observed_hour >= date_trunc('hour', now()) - make_interval(hours => :hours)
order by observed_hour, zone_id
"""

ACTIVE_SQL = """
select vessel_type_group, flag_country, motion_state, active_vessels
from {s}.mart_active_vessels
where window_label = :window
order by active_vessels desc
"""

SPEED_SQL = """
select observed_hour, zone_id, vessel_type_group, moving_vessels,
       avg_speed_knots, median_speed_knots, p95_speed_knots
from {s}.mart_speed_stats
where observed_hour >= date_trunc('hour', now()) - make_interval(hours => :hours)
order by observed_hour
"""

PORT_CALLS_SQL = """
select port_call_id, mmsi, vessel_name, vessel_type_group, port_locode, port_name,
       arrival_at, departure_at, duration_minutes, berth_state, previous_port_locode
from {s}.fct_port_calls
where arrival_at >= now() - make_interval(hours => :hours)
order by arrival_at desc
limit :limit
"""

PORT_TRAFFIC_SQL = """
select t.port_locode, p.port_name, t.traffic_date, t.vessel_type_group, t.arrivals,
       t.departures, t.avg_call_minutes, t.calls_at_berth, t.calls_at_anchor
from {s}.mart_port_traffic_daily t
left join {s}.ports p on p.locode = t.port_locode
where t.traffic_date >= current_date - make_interval(days => :days)
order by t.traffic_date desc, t.arrivals desc
"""

DESTINATIONS_SQL = """
select destination_locode, destination_port_name, destination_status, vessels
from {s}.mart_destinations
order by vessels desc
"""

ETA_SQL = """
select mmsi, vessel_name, vessel_type_group, destination, destination_locode, declared_eta,
       computed_eta, remaining_distance_nm, recent_speed_knots, eta_deviation_hours, eta_status,
       last_observed_at
from {s}.mart_eta
order by abs(coalesce(eta_deviation_hours, 0)) desc
limit :limit
"""

FEED_SQL = """
select observed_hour, source, raw_messages, messages, messages_per_minute, filtered_rate,
       vessels, vessels_without_static, vessels_without_static_rate,
       avg_latency_seconds, p95_latency_seconds
from {s}.mart_feed_quality
where observed_hour >= date_trunc('hour', now()) - make_interval(hours => :hours)
order by observed_hour
"""

VESSEL_SCORES_SQL = """
select activity, score_kpi_id, risk_score, risk_level, contributing_kpis, kpi_events
from {s}.mart_risk_scores
where mmsi = :mmsi
order by risk_score desc
"""
