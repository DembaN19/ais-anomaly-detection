{{ bucket_aggregate_config('observed_hour', extra_keys=['zone_id']) }}

select
    observed_hour,
    zone_id,
    count(distinct mmsi) as active_vessels,
    sum(position_count) as position_events,
    avg(avg_speed_knots) as avg_speed_knots,
    max(max_speed_knots) as max_speed_knots
from {{ ref('int_vessel_hourly') }}
where {{ in_reprocess_window('observed_hour') }}
group by 1, 2
