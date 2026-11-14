"""Read-only endpoints over the dbt `analytics` schema (KPI_metier.md marts).

Every endpoint but feed quality takes an optional `zone` (id of the zone catalog, see
zones.py). Rows that carry a position are kept when it falls inside the zone polygon
(PostGIS); vessel-level figures use the vessel's last known position (dim_vessel). Marts
pre-aggregated without position (dashboard, active vessels, destinations) are recomputed
from dim_vessel for a zone.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal

import shapely
from fastapi import APIRouter, Depends, HTTPException, Query
from shapely import STRtree
from shapely.geometry import shape
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from .zones import load_catalog

ANALYTICS_UNAVAILABLE = (
    "Tables analytiques absentes : le DAG Airflow ais_transformations (dbt) n'a pas encore tourné."
)

# PostgreSQL error code of a missing table.
UNDEFINED_TABLE = "42P01"

# Mirror of the dbt_project.yml vars, for the figures recomputed per zone.
DASHBOARD_WINDOW_MINUTES = 15  # dashboard_window_minutes
ACTIVE_WINDOW_MINUTES = {"30min": 30, "24h": 24 * 60}  # active_window_minutes, daily_window_hours
DAILY_WINDOW_HOURS = 24  # daily_window_hours
MOVING_SOG_KNOTS = 0.5  # moving_sog_knots

RiskLevel = Literal["vert", "orange", "rouge"]
Activity = Literal["peche_inn", "narcotrafic", "sanctions"]
ActiveWindow = Literal["30min", "24h"]


@dataclass(frozen=True)
class ZoneScope:
    """Zone an analytics query is restricted to.

    Attributes:
        id: Zone id in the catalog.
        kind: operational, business (zone_id of the dbt marts) or eez.
        geojson: Geometry as GeoJSON text, parsed by PostGIS.
        bbox: (xmin, ymin, xmax, ymax), to prefilter raw positions before the polygon test.
    """

    id: str
    kind: str
    geojson: str
    bbox: tuple[float, float, float, float]


# Bound parameter of a query run without zone restriction.
NO_ZONE: dict[str, Any] = {"zone_geom": None}


def zone_params(zone: ZoneScope | None) -> dict[str, Any]:
    """Bound parameters of the zone condition.

    Args:
        zone: Zone to restrict to, or None for the whole world.

    Returns:
        The `zone_geom` parameter.
    """
    return {"zone_geom": zone.geojson if zone else None}


@cache
def _zone_scope(geo_dir: str, zone_id: str) -> ZoneScope | None:
    """Resolve a zone id of the catalog, once per zone.

    Args:
        geo_dir: Directory of the zone catalog.
        zone_id: Zone id.

    Returns:
        The zone, or None when the id is unknown.
    """
    feature = load_catalog(geo_dir).features.get(zone_id)
    if feature is None:
        return None
    # Exact bounds (the catalog bbox is rounded and could cut the zone edge).
    xmin, ymin, xmax, ymax = shape(feature["geometry"]).bounds
    return ZoneScope(
        id=zone_id,
        kind=feature["properties"]["kind"],
        geojson=json.dumps(feature["geometry"]),
        bbox=(xmin, ymin, xmax, ymax),
    )


@dataclass(frozen=True)
class ZoneIndex:
    """Spatial index of the zone catalog, to place many points at once.

    Attributes:
        ids: Zone ids, in the order of the tree geometries.
        tree: STRtree over the zone geometries.
    """

    ids: tuple[str, ...]
    tree: STRtree


@cache
def _zone_index(geo_dir: str) -> ZoneIndex:
    """Build the spatial index of a zone catalog, once per directory.

    Args:
        geo_dir: Directory of the zone catalog.

    Returns:
        The index.
    """
    features = load_catalog(geo_dir).features
    geometries = [shape(feature["geometry"]) for feature in features.values()]
    return ZoneIndex(ids=tuple(features), tree=STRtree(geometries))


def count_vessels_by_zone(
    geo_dir: str, positions: list[tuple[float, float]], exclude: str | None = None
) -> list[dict[str, Any]]:
    """Count the vessels whose position lies in each zone of the catalog.

    Zones overlap (an EEZ inside the operational area), so a vessel counts in every zone
    that contains it. Done in Python: binding the ~300 catalog polygons to PostGIS on every
    call would cost more than testing a few hundred points against an in-memory index.

    Args:
        geo_dir: Directory of the zone catalog.
        positions: (longitude, latitude) of each vessel.
        exclude: Zone left out of the result (the zone the request is filtered on).

    Returns:
        zone_id, name, kind and active_vessels of each non-empty zone, busiest first.
    """
    if not positions:
        return []
    index = _zone_index(geo_dir)
    _, zone_positions = index.tree.query(shapely.points(positions), predicate="intersects")
    counts = Counter(index.ids[i] for i in zone_positions)
    counts.pop(exclude, None)
    features = load_catalog(geo_dir).features
    items = [
        {
            "zone_id": zone_id,
            "name": features[zone_id]["properties"].get("name", zone_id),
            "kind": features[zone_id]["properties"]["kind"],
            "active_vessels": count,
        }
        for zone_id, count in counts.items()
    ]
    return sorted(items, key=lambda item: (-item["active_vessels"], item["name"]))


def in_zone(lon: str, lat: str) -> str:
    """SQL condition: the point (lon, lat) lies in the `:zone_geom` zone, if one is given.

    The zone geometry is parsed once per query (uncorrelated scalar subquery).

    Args:
        lon: SQL expression of the longitude.
        lat: SQL expression of the latitude.

    Returns:
        The condition, true for every row when `:zone_geom` is NULL.
    """
    return (
        "(cast(:zone_geom as text) is null or ST_Intersects("
        "(select ST_SetSRID(ST_GeomFromGeoJSON(cast(:zone_geom as text)), 4326)), "
        f"ST_SetSRID(ST_MakePoint({lon}, {lat}), 4326)))"
    )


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


def build_router(
    get_session: Callable[[], AsyncIterator[AsyncSession]], schema: str, geo_dir: str
) -> APIRouter:
    """Build the analytics router.

    Args:
        get_session: Dependency yielding a database session.
        schema: Schema holding the dbt marts (validated identifier).
        geo_dir: Directory of the zone catalog, for the `zone` filter.

    Returns:
        The router, mounted under /api/v1/analytics.
    """
    router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])

    async def fetch(session: AsyncSession, sql: str, params: dict[str, Any]) -> list[dict]:
        return await fetch_analytics(session, schema, sql, params)

    def zone_scope(
        zone: str | None = Query(
            None, max_length=128, description="Id d'une zone de /api/v1/zones (défaut : monde)"
        ),
    ) -> ZoneScope | None:
        """Resolve the `zone` query parameter (404 when unknown)."""
        if zone is None:
            return None
        scope = _zone_scope(geo_dir, zone)
        if scope is None:
            raise HTTPException(status_code=404, detail="zone not found")
        return scope

    @router.get("/dashboard")
    async def dashboard(
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Synthèse du tableau de bord (mart_dashboard_kpis, recalculée pour une zone)."""
        if zone is None:
            rows = await fetch(session, "select * from {s}.mart_dashboard_kpis", {})
        else:
            rows = await fetch(
                session,
                ZONE_DASHBOARD_SQL,
                {
                    **zone_params(zone),
                    "dashboard_minutes": DASHBOARD_WINDOW_MINUTES,
                    "active_minutes": ACTIVE_WINDOW_MINUTES["30min"],
                    "daily_hours": DAILY_WINDOW_HOURS,
                    "moving_sog": MOVING_SOG_KNOTS,
                },
            )
        return rows[0] if rows else {}

    @router.get("/anomalies")
    async def anomalies(
        hours: int = Query(24, ge=1, le=24 * 90),
        criterion: str | None = Query(None, pattern=r"^C\d{2}$"),
        mmsi: int | None = None,
        limit: int = Query(200, ge=1, le=2000),
        zone: ZoneScope | None = Depends(zone_scope),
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
                **zone_params(zone),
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
        zone: ZoneScope | None = Depends(zone_scope),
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
                **zone_params(zone),
            },
        )
        return {"items": items}

    @router.get("/risk-scores")
    async def risk_scores(
        levels: list[RiskLevel] = Query(["orange", "rouge"]),
        activity: Activity | None = None,
        limit: int = Query(100, ge=1, le=1000),
        zone: ZoneScope | None = Depends(zone_scope),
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
                **zone_params(zone),
            },
        )
        return {"items": items}

    @router.get("/traffic")
    async def traffic(
        hours: int = Query(24, ge=1, le=24 * 90),
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Navires actifs et temps de présence par zone et par heure (S03).

        Une zone métier est lue dans fct_zone_traffic ; toute autre zone est recalculée à
        partir des positions (sans temps de présence).
        """
        if zone is not None and zone.kind != "business":
            xmin, ymin, xmax, ymax = zone.bbox
            items = await fetch(
                session,
                ZONE_TRAFFIC_SQL,
                {
                    "hours": hours,
                    "zone_id": zone.id,
                    "xmin": xmin,
                    "ymin": ymin,
                    "xmax": xmax,
                    "ymax": ymax,
                    **zone_params(zone),
                },
            )
        else:
            items = await fetch(
                session, TRAFFIC_SQL, {"hours": hours, "zone_id": zone.id if zone else None}
            )
        return {"items": items}

    @router.get("/active-vessels")
    async def active_vessels(
        window: ActiveWindow = "24h",
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Navires actifs par type, pavillon et état de mouvement (S01)."""
        if zone is None:
            items = await fetch(session, ACTIVE_SQL, {"window": window})
        else:
            items = await fetch(
                session,
                ZONE_ACTIVE_SQL,
                {
                    "window_minutes": ACTIVE_WINDOW_MINUTES[window],
                    "moving_sog": MOVING_SOG_KNOTS,
                    **zone_params(zone),
                },
            )
        return {"items": items}

    @router.get("/zone-vessels")
    async def zone_vessels(
        window: ActiveWindow = "24h",
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Navires actifs par zone du catalogue, d'après leur dernière position."""
        rows = await fetch(
            session,
            ZONE_VESSEL_POSITIONS_SQL,
            {"window_minutes": ACTIVE_WINDOW_MINUTES[window], **zone_params(zone)},
        )
        positions = [(row["longitude"], row["latitude"]) for row in rows]
        return {"items": count_vessels_by_zone(geo_dir, positions, zone.id if zone else None)}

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
        days: int = Query(7, ge=1, le=90),
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Arrivées, départs et durée d'escale par port et par jour (S06)."""
        items = await fetch(session, PORT_TRAFFIC_SQL, {"days": days, **zone_params(zone)})
        return {"items": items}

    @router.get("/destinations")
    async def destinations(
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """Navires actifs par destination normalisée (S04)."""
        if zone is None:
            items = await fetch(session, DESTINATIONS_SQL, {})
        else:
            items = await fetch(
                session,
                ZONE_DESTINATIONS_SQL,
                {"daily_hours": DAILY_WINDOW_HOURS, **zone_params(zone)},
            )
        return {"items": items}

    @router.get("/eta")
    async def eta(
        limit: int = Query(200, ge=1, le=2000),
        zone: ZoneScope | None = Depends(zone_scope),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        """ETA déclarées et calculées des navires actifs (S05)."""
        items = await fetch(session, ETA_SQL, {"limit": limit, **zone_params(zone)})
        return {"items": items}

    @router.get("/feed-quality")
    async def feed_quality(
        hours: int = Query(24, ge=1, le=24 * 90), session: AsyncSession = Depends(get_session)
    ) -> dict[str, Any]:
        """Qualité du flux par heure et par source (S07), tous flux confondus : sans zone."""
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
                **NO_ZONE,
            },
        )
        return {"vessel": rows[0], "risk_scores": scores, "anomalies": recent}

    return router


# `{{s}}` is the analytics schema (filled by fetch_analytics). Optional filters are cast so
# asyncpg can type a NULL parameter.
ANOMALIES_SQL = f"""
select a.anomaly_id, a.criterion_id, a.criterion_label, a.mmsi, v.vessel_name, a.other_mmsi,
       a.started_at, a.ended_at, a.duration_minutes, a.latitude, a.longitude, a.zone_id, a.details
from {{s}}.fct_anomaly_events a
left join {{s}}.dim_vessel v on v.mmsi = a.mmsi
where a.started_at >= now() - make_interval(hours => :hours)
  and (cast(:criterion as text) is null or a.criterion_id = :criterion)
  and (cast(:mmsi as bigint) is null or a.mmsi = :mmsi or a.other_mmsi = :mmsi)
  and {in_zone("a.longitude", "a.latitude")}
order by a.started_at desc
limit :limit
"""

KPI_EVENTS_SQL = f"""
select k.kpi_event_id, k.kpi_id, k.activity, k.mmsi, v.vessel_name, k.other_mmsi,
       k.started_at, k.ended_at, k.latitude, k.longitude, k.zone_id, k.source_criterion, k.details
from {{s}}.fct_kpi_events k
left join {{s}}.dim_vessel v on v.mmsi = k.mmsi
where k.started_at >= now() - make_interval(hours => :hours)
  and (cast(:activity as text) is null or k.activity = :activity)
  and (cast(:kpi_id as text) is null or k.kpi_id = :kpi_id)
  and (cast(:mmsi as bigint) is null or k.mmsi = :mmsi or k.other_mmsi = :mmsi)
  and {in_zone("k.longitude", "k.latitude")}
order by k.started_at desc
limit :limit
"""

# A vessel belongs to a zone through its last known position.
RISK_SQL = f"""
select r.mmsi, v.vessel_name, v.flag_country, v.vessel_type_group, r.activity, r.score_kpi_id,
       r.risk_score, r.risk_level, r.weighted_signal, r.coef_zone, r.coef_profil,
       r.kpi_events, r.contributing_kpis, v.last_latitude, v.last_longitude, v.last_observed_at
from {{s}}.mart_risk_scores r
left join {{s}}.dim_vessel v on v.mmsi = r.mmsi
where r.risk_level = any(:levels)
  and (cast(:activity as text) is null or r.activity = :activity)
  and {in_zone("v.last_longitude", "v.last_latitude")}
order by r.risk_score desc, r.mmsi
limit :limit
"""

TRAFFIC_SQL = """
select observed_hour, zone_id, active_vessels, average_speed_knots, presence_hours
from {s}.fct_zone_traffic
where observed_hour >= date_trunc('hour', now()) - make_interval(hours => :hours)
  and (cast(:zone_id as text) is null or zone_id = :zone_id)
order by observed_hour, zone_id
"""

# Hourly vessels of a zone that is not a dbt business zone, from the positions: the bounding
# box (plain comparisons) discards most rows before the polygon test.
ZONE_TRAFFIC_SQL = f"""
select p.observed_hour, cast(:zone_id as text) as zone_id,
       count(distinct p.mmsi) as active_vessels,
       avg(p.sog_knots) as average_speed_knots,
       cast(null as double precision) as presence_hours
from {{s}}.fct_vessel_position p
where p.observed_at >= date_trunc('hour', now()) - make_interval(hours => :hours)
  and p.longitude between :xmin and :xmax
  and p.latitude between :ymin and :ymax
  and {in_zone("p.longitude", "p.latitude")}
group by p.observed_hour
order by p.observed_hour
"""

ACTIVE_SQL = """
select vessel_type_group, flag_country, motion_state, active_vessels
from {s}.mart_active_vessels
where window_label = :window
order by active_vessels desc
"""

# mart_active_vessels for the vessels whose last position is in the zone.
ZONE_ACTIVE_SQL = f"""
select v.vessel_type_group, v.flag_country,
       case when v.last_sog_knots > :moving_sog then 'en_mouvement' else 'a_l_arret' end
           as motion_state,
       count(*) as active_vessels
from {{s}}.dim_vessel v
where v.last_observed_at >= now() - make_interval(mins => :window_minutes)
  and {in_zone("v.last_longitude", "v.last_latitude")}
group by 1, 2, 3
order by active_vessels desc
"""

# Last position of the active vessels, placed in the catalog zones by count_vessels_by_zone.
ZONE_VESSEL_POSITIONS_SQL = f"""
select v.last_longitude as longitude, v.last_latitude as latitude
from {{s}}.dim_vessel v
where v.last_observed_at >= now() - make_interval(mins => :window_minutes)
  and v.last_longitude is not null
  and v.last_latitude is not null
  and {in_zone("v.last_longitude", "v.last_latitude")}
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

PORT_TRAFFIC_SQL = f"""
select t.port_locode, p.port_name, t.traffic_date, t.vessel_type_group, t.arrivals,
       t.departures, t.avg_call_minutes, t.calls_at_berth, t.calls_at_anchor
from {{s}}.mart_port_traffic_daily t
left join {{s}}.ports p on p.locode = t.port_locode
where t.traffic_date >= current_date - make_interval(days => :days)
  and {in_zone("p.longitude", "p.latitude")}
order by t.traffic_date desc, t.arrivals desc
"""

DESTINATIONS_SQL = """
select destination_locode, destination_port_name, destination_status, vessels
from {s}.mart_destinations
order by vessels desc
"""

# mart_destinations for the vessels whose last position is in the zone.
ZONE_DESTINATIONS_SQL = f"""
select coalesce(v.destination_locode, 'INCONNU') as destination_locode,
       coalesce(p.port_name, 'Non reconnue') as destination_port_name,
       v.destination_status,
       count(*) as vessels
from {{s}}.dim_vessel v
left join {{s}}.ports p on p.locode = v.destination_locode
where v.last_observed_at >= now() - make_interval(hours => :daily_hours)
  and {in_zone("v.last_longitude", "v.last_latitude")}
group by 1, 2, 3
order by vessels desc
"""

ETA_SQL = f"""
select e.mmsi, e.vessel_name, e.vessel_type_group, e.destination, e.destination_locode,
       e.declared_eta, e.computed_eta, e.remaining_distance_nm, e.recent_speed_knots,
       e.eta_deviation_hours, e.eta_status, e.last_observed_at
from {{s}}.mart_eta e
left join {{s}}.dim_vessel v on v.mmsi = e.mmsi
where {in_zone("v.last_longitude", "v.last_latitude")}
order by abs(coalesce(e.eta_deviation_hours, 0)) desc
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

# mart_dashboard_kpis for one zone, from the vessels whose last position is in it (the global
# mart averages each vessel's speed over the window; here its last speed is used).
ZONE_DASHBOARD_SQL = f"""
with zone_vessels as (
    select v.mmsi, v.last_observed_at, v.last_sog_knots, v.destination, v.destination_status
    from {{s}}.dim_vessel v
    where v.last_observed_at >= now() - make_interval(hours => :daily_hours)
      and {in_zone("v.last_longitude", "v.last_latitude")}
),

zone_risks as (
    select r.mmsi, r.risk_level
    from {{s}}.mart_risk_scores r
    join {{s}}.dim_vessel v on v.mmsi = r.mmsi
    where {in_zone("v.last_longitude", "v.last_latitude")}
)

select
    now() as generated_at,
    (select count(*) from zone_vessels
      where last_observed_at >= now() - make_interval(mins => :dashboard_minutes))
        as active_vessels,
    (select count(*) from zone_vessels
      where last_observed_at >= now() - make_interval(mins => :active_minutes)
        and last_sog_knots > :moving_sog) as moving_vessels,
    (select count(*) from zone_vessels
      where last_observed_at >= now() - make_interval(mins => :active_minutes)
        and coalesce(last_sog_knots, 0) <= :moving_sog) as stopped_vessels,
    (select cast(avg(last_sog_knots) as double precision) from zone_vessels
      where last_observed_at >= now() - make_interval(mins => :dashboard_minutes)
        and last_sog_knots > :moving_sog) as average_speed_knots,
    (select count(*) from zone_vessels
      where last_observed_at >= now() - make_interval(mins => :dashboard_minutes)
        and destination is not null) as vessels_with_destination,
    (select cast(avg(case when destination_status <> 'reconnue' then 1 else 0 end)
                 as double precision)
       from zone_vessels) as destination_unknown_rate,
    (select cast(extract(epoch from now() - max(last_observed_at)) as double precision)
       from zone_vessels) as freshness_seconds,
    (select count(*) from {{s}}.fct_anomaly_events a
      where a.started_at >= now() - make_interval(hours => 24)
        and {in_zone("a.longitude", "a.latitude")}) as anomaly_events_24h,
    (select count(*) from {{s}}.fct_kpi_events k
      where k.started_at >= now() - make_interval(hours => 24)
        and {in_zone("k.longitude", "k.latitude")}) as kpi_events_24h,
    (select count(distinct mmsi) from zone_risks where risk_level = 'orange') as vessels_orange,
    (select count(distinct mmsi) from zone_risks where risk_level = 'rouge') as vessels_red
"""

VESSEL_SCORES_SQL = """
select activity, score_kpi_id, risk_score, risk_level, contributing_kpis, kpi_events
from {s}.mart_risk_scores
where mmsi = :mmsi
order by risk_score desc
"""
