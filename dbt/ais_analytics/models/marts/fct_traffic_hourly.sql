{{ config(materialized='table') }}

select
    observed_hour,
    zone_id,
    count(distinct mmsi) as active_vessels,
    sum(position_count) as position_events,
    avg(avg_speed_knots) as avg_speed_knots,
    max(max_speed_knots) as max_speed_knots
from {{ ref('int_vessel_hourly') }}
group by 1, 2
order by 1
