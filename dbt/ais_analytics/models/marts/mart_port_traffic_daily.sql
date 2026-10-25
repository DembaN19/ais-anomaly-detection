-- S06 Trafic par port et par jour : arrivées, départs, durée moyenne d'escale, navires à quai
-- et au mouillage, par type de navire.
with arrivals as (
    select
        port_locode, cast(arrival_at as date) as traffic_date, vessel_type_group,
        count(*) as arrivals,
        avg(duration_minutes) as avg_call_minutes,
        sum(case when berth_state = 'a_quai' then 1 else 0 end) as calls_at_berth,
        sum(case when berth_state = 'mouillage' then 1 else 0 end) as calls_at_anchor
    from {{ ref('fct_port_calls') }}
    group by 1, 2, 3
),

departures as (
    select port_locode, cast(departure_at as date) as traffic_date, vessel_type_group,
           count(*) as departures
    from {{ ref('fct_port_calls') }}
    group by 1, 2, 3
)

select
    coalesce(a.port_locode, d.port_locode) as port_locode,
    coalesce(a.traffic_date, d.traffic_date) as traffic_date,
    coalesce(a.vessel_type_group, d.vessel_type_group) as vessel_type_group,
    coalesce(a.arrivals, 0) as arrivals,
    coalesce(d.departures, 0) as departures,
    a.avg_call_minutes,
    coalesce(a.calls_at_berth, 0) as calls_at_berth,
    coalesce(a.calls_at_anchor, 0) as calls_at_anchor
from arrivals a
full outer join departures d
  on d.port_locode = a.port_locode
 and d.traffic_date = a.traffic_date
 and d.vessel_type_group = a.vessel_type_group
