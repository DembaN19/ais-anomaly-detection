-- S02 Vitesse : navires en mouvement (SOG > 0,5 nd) seulement, moyenne par navire puis entre
-- navires pour ne pas surpondérer ceux qui émettent le plus ; médiane et 95e percentile.
{{ bucket_aggregate_config('observed_hour', extra_keys=['zone_id']) }}

with per_vessel as (
    select
        date_trunc('hour', observed_at) as observed_hour,
        coalesce(zone_id, 'hors_zone') as zone_id,
        vessel_type_group,
        mmsi,
        avg(sog_knots) as vessel_avg_sog
    from {{ ref('stg_vessel_position_events') }}
    where sog_knots > {{ var('moving_sog_knots') }}
      and {{ in_reprocess_window('observed_at') }}
    group by 1, 2, 3, 4
)

select
    observed_hour,
    zone_id,
    vessel_type_group,
    count(*) as moving_vessels,
    avg(vessel_avg_sog) as avg_speed_knots,
    percentile_cont(0.5) within group (order by vessel_avg_sog) as median_speed_knots,
    percentile_cont(0.95) within group (order by vessel_avg_sog) as p95_speed_knots
from per_vessel
group by 1, 2, 3
