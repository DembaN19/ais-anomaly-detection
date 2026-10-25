-- Changements de destination déclarée hors port (base du second volet de KPI-D6).
{{ episode_config(time_col='ended_at') }}

with declared as (
    select mmsi, observed_at, latitude, longitude, zone_id, in_port,
           {{ normalize_destination('destination') }} as destination_token
    from {{ ref('int_position_segments') }}
    where destination is not null
),

{% if is_incremental() %}
-- Last declaration before the window gives the starting destination.
scoped as (
    select * from declared where observed_at >= {{ reprocess_start() }}
    union all
    select mmsi, observed_at, latitude, longitude, zone_id, in_port, destination_token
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

sequenced as (
    select
        *,
        lag(destination_token) over (partition by mmsi order by observed_at) as prev_destination_token,
        lag(observed_at) over (partition by mmsi order by observed_at) as prev_observed_at
    from scoped
)

select
    mmsi, prev_observed_at as started_at, observed_at as ended_at, latitude, longitude, zone_id,
    prev_destination_token, destination_token
from sequenced
where prev_destination_token is not null
  and destination_token <> prev_destination_token
  and not in_port
  {%- if is_incremental() %}
  and observed_at >= {{ reprocess_start() }}
  {%- endif %}
