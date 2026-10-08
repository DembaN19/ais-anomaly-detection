{{ config(materialized='table') }}

with ranked as (
    select
        event_id, source, observed_at, ingested_at, mmsi, latitude, longitude,
        sog_knots, cog_deg, heading_deg, zone_id, payload,
        row_number() over (partition by event_id order by ingested_at desc) as rn
    from {{ source('serving', 'vessel_position_events') }}
    where latitude between -90 and 90
      and longitude between -180 and 180
)
select event_id, source, observed_at, ingested_at, mmsi, latitude, longitude,
       sog_knots, cog_deg, heading_deg, zone_id, payload
from ranked
where rn = 1
