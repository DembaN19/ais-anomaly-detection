-- C14 Variation de tirant d'eau sans escale : tirant d'eau déclaré modifié de plus de 1 m ou
-- 10 % sans escale (C15) entre les deux déclarations.
with draughts as (
    select
        mmsi, observed_at, latitude, longitude, zone_id, draught_m,
        lag(draught_m) over (partition by mmsi order by observed_at) as prev_draught_m,
        lag(observed_at) over (partition by mmsi order by observed_at) as prev_observed_at
    from {{ ref('stg_vessel_position_events') }}
    where draught_m is not null
),

changes as (
    select *
    from draughts
    where prev_draught_m is not null
      and draught_m <> prev_draught_m
      and (
          abs(draught_m - prev_draught_m) > {{ var('c14_draught_delta_m') }}
          or abs(draught_m - prev_draught_m) / prev_draught_m * 100 > {{ var('c14_draught_delta_pct') }}
      )
)

select
    c.mmsi, c.prev_observed_at as started_at, c.observed_at as ended_at,
    c.latitude, c.longitude, c.zone_id, c.prev_draught_m, c.draught_m
from changes c
where not exists (
    select 1
    from {{ ref('c15_port_calls') }} pc
    where pc.mmsi = c.mmsi
      and pc.arrival_at <= c.observed_at
      and pc.departure_at >= c.prev_observed_at
)
