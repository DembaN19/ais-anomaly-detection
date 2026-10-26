{{ config(materialized='view') }}

select
    p.event_id, p.source, p.observed_at, p.ingested_at, p.mmsi,
    -- Derived from the MMSI rather than read from silver, so it never depends on a stored column.
    cast(floor(p.mmsi / 1000000) as integer) as mid,
    p.latitude, p.longitude,
    p.sog_knots, p.cog_deg, p.heading_deg, p.zone_id, p.payload,
    p.imo, p.vessel_name, p.vessel_type, p.destination, p.eta, p.navigational_status, p.draught_m,
    p.processed_at,
    {{ vessel_type_group('p.vessel_type') }} as vessel_type_group,
    coalesce(f.flag_country, 'Inconnu') as flag_country
from {{ ref('silver_ais_positions') }} p
left join {{ ref('mid_flags') }} f on f.mid = cast(floor(p.mmsi / 1000000) as integer)
