{{ config(materialized='table') }}

select
    observed_hour,
    zone_id,
    count(distinct mmsi) as active_vessels,
    avg(avg_speed_knots) as average_speed_knots
from {{ ref('int_vessel_hourly') }}
where zone_id is not null
group by 1, 2
