{{ bucket_aggregate_config('observed_hour', extra_keys=['mmsi']) }}

select
    mmsi,
    zone_id,
    date_trunc('hour', observed_at) as observed_hour,
    count(*) as position_count,
    avg(sog_knots) as avg_speed_knots,
    max(sog_knots) as max_speed_knots,
    min(observed_at) as first_seen_at,
    max(observed_at) as last_seen_at
from {{ ref('stg_vessel_position_events') }}
where {{ in_reprocess_window('observed_at') }}
group by 1, 2, 3
