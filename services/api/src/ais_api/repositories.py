from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ACTIVE_SQL = text("""
SELECT mmsi, imo, vessel_name, latitude, longitude, sog_knots, cog_deg,
       heading_deg, vessel_type, destination, eta, observed_at, updated_at, zone_id
FROM serving.vessel_current
WHERE observed_at >= now() - make_interval(mins => :freshness_minutes)
ORDER BY mmsi
LIMIT :limit OFFSET :offset
""")

DETAIL_SQL = text("""
SELECT mmsi, imo, vessel_name, latitude, longitude, sog_knots, cog_deg,
       heading_deg, vessel_type, destination, eta, observed_at, updated_at, zone_id
FROM serving.vessel_current
WHERE mmsi = :mmsi
""")

TRACK_SQL = text("""
SELECT event_id, mmsi, latitude, longitude, sog_knots, cog_deg, observed_at, zone_id
FROM serving.vessel_position_events
WHERE mmsi = :mmsi
  AND observed_at >= now() - make_interval(hours => :hours)
ORDER BY observed_at
LIMIT :limit
""")

KPI_SQL = text("""
SELECT
  count(*) FILTER (WHERE observed_at >= now() - interval '15 minutes') AS active_vessels,
  avg(sog_knots) FILTER (WHERE observed_at >= now() - interval '15 minutes') AS average_speed_knots,
  count(*) FILTER (
    WHERE destination IS NOT NULL AND observed_at >= now() - interval '15 minutes'
  ) AS vessels_with_destination,
  count(*) FILTER (WHERE observed_at < now() - interval '15 minutes') AS stale_vessels,
  EXTRACT(EPOCH FROM (now() - max(observed_at))) AS freshness_seconds
FROM serving.vessel_current
""")


async def fetch_active(
    session: AsyncSession, limit: int, offset: int, freshness_minutes: int
) -> list[dict[str, Any]]:
    result = await session.execute(
        ACTIVE_SQL, {"limit": limit, "offset": offset, "freshness_minutes": freshness_minutes}
    )
    return [dict(row._mapping) for row in result]


async def fetch_detail(session: AsyncSession, mmsi: int) -> dict[str, Any] | None:
    result = await session.execute(DETAIL_SQL, {"mmsi": mmsi})
    row = result.first()
    return dict(row._mapping) if row else None


async def fetch_track(
    session: AsyncSession, mmsi: int, hours: int, limit: int
) -> list[dict[str, Any]]:
    result = await session.execute(TRACK_SQL, {"mmsi": mmsi, "hours": hours, "limit": limit})
    return [dict(row._mapping) for row in result]


async def fetch_kpis(session: AsyncSession) -> dict[str, Any]:
    result = await session.execute(KPI_SQL)
    row = result.one()
    return dict(row._mapping)
