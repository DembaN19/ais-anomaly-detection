-- One row per (hour, zone); GROUP BY treats NULL zones as a single group.
select observed_hour, zone_id, count(*) as rows_per_grain
from {{ ref('fct_traffic_hourly') }}
group by observed_hour, zone_id
having count(*) > 1
