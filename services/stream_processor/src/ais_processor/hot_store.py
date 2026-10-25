from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from libs.ais_common.schemas import AISPosition

UPSERT_SQL = text("""
INSERT INTO serving.vessel_position_events
(event_id, mmsi, observed_at, ingested_at, latitude, longitude, sog_knots, cog_deg,
 heading_deg, source, payload, zone_id)
VALUES
(:event_id, :mmsi, :observed_at, :ingested_at, :latitude, :longitude, :sog_knots, :cog_deg,
 :heading_deg, :source, CAST(:payload AS jsonb), :zone_id)
ON CONFLICT (event_id) DO NOTHING
""")

CURRENT_SQL = text("""
INSERT INTO serving.vessel_current
(mmsi, imo, vessel_name, latitude, longitude, sog_knots, cog_deg, heading_deg, vessel_type,
 destination, eta, observed_at, updated_at, position, zone_id)
VALUES
(:mmsi, :imo, :vessel_name, :latitude, :longitude, :sog_knots, :cog_deg, :heading_deg,
 :vessel_type, :destination, :eta, :observed_at, now(),
 ST_SetSRID(ST_MakePoint(:longitude, :latitude), 4326), :zone_id)
ON CONFLICT (mmsi) DO UPDATE SET
    imo = EXCLUDED.imo,
    vessel_name = EXCLUDED.vessel_name,
    latitude = EXCLUDED.latitude,
    longitude = EXCLUDED.longitude,
    sog_knots = EXCLUDED.sog_knots,
    cog_deg = EXCLUDED.cog_deg,
    heading_deg = EXCLUDED.heading_deg,
    vessel_type = EXCLUDED.vessel_type,
    destination = EXCLUDED.destination,
    eta = EXCLUDED.eta,
    observed_at = EXCLUDED.observed_at,
    updated_at = now(),
    position = EXCLUDED.position,
    zone_id = EXCLUDED.zone_id
WHERE serving.vessel_current.observed_at <= EXCLUDED.observed_at
""")


class HotStore:
    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def upsert(self, event: AISPosition, zone_id: str | None = None) -> None:
        async with self.engine.begin() as conn:
            # Native types: asyncpg rejects ISO strings for timestamptz columns.
            params = event.model_dump()
            params["zone_id"] = zone_id
            params["payload"] = event.model_dump_json()
            await conn.execute(UPSERT_SQL, params)
            await conn.execute(CURRENT_SQL, params)
