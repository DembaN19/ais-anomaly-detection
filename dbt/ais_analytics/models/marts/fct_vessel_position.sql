{{ config(materialized='table') }}

select
    event_id,
    mmsi,
    observed_at,
    ingested_at,
    latitude,
    longitude,
    sog_knots,
    cog_deg,
    heading_deg,
    zone_id,
    date_trunc('hour', observed_at) as observed_hour,
    {{ seconds_between('ingested_at', 'observed_at') }} as ingestion_latency_seconds
from {{ ref('stg_vessel_position_events') }}
