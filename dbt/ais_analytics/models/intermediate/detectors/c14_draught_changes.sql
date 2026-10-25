-- C14 Variation de tirant d'eau sans escale : tirant d'eau déclaré modifié de plus de 1 m ou
-- 10 % sans escale (C15) entre les deux déclarations.
{{ episode_config() }}

with declared as (
    select mmsi, observed_at, latitude, longitude, zone_id, draught_m
    from {{ ref('int_position_segments') }}
    where draught_m is not null
),

{% if is_incremental() %}
-- Last declaration before the window gives the starting draught.
scoped as (
    select * from declared where observed_at >= {{ reprocess_start() }}
    union all
    select mmsi, observed_at, latitude, longitude, zone_id, draught_m
    from (
        select d.*, row_number() over (partition by d.mmsi order by d.observed_at desc) as rn
        from declared d
        where d.observed_at < {{ reprocess_start() }}
          and d.mmsi in (select mmsi from declared where observed_at >= {{ reprocess_start() }})
    ) last_before
    where rn = 1
),
{% else %}
scoped as (
    select * from declared
),
{% endif %}

draughts as (
    select
        *,
        lag(draught_m) over (partition by mmsi order by observed_at) as prev_draught_m,
        lag(observed_at) over (partition by mmsi order by observed_at) as prev_observed_at
    from scoped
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
where {% if is_incremental() %}c.observed_at >= {{ reprocess_start() }} and {% endif %}not exists (
    select 1
    from {{ ref('c15_port_calls') }} pc
    where pc.mmsi = c.mmsi
      and pc.started_at <= c.observed_at
      and pc.ended_at >= c.prev_observed_at
)
