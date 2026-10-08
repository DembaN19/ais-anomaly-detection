{{ config(materialized='view') }}

select
    event_id, source, observed_at, ingested_at, mmsi, latitude, longitude,
    sog_knots, cog_deg, heading_deg, zone_id, payload
from {{ ref('silver_ais_positions') }}
