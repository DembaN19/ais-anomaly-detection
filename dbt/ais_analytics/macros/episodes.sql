{#
  Gaps and islands: keeps the rows where `condition` holds and numbers each run of
  consecutive matching rows (island_id) per `partition_by`. A run also breaks when
  `break_condition` is true on a row (e.g. a long silence before it).
#}
{% macro islands(relation, partition_by, order_by, condition, break_condition='false') -%}
  with __flagged as (
      select *, coalesce({{ condition }}, false) as in_state
      from {{ relation }}
  ),
  __marked as (
      select *,
          case
              when in_state and (
                  coalesce(lag(in_state) over (partition by {{ partition_by }} order by {{ order_by }}), false) = false
                  or coalesce({{ break_condition }}, false)
              ) then 1 else 0
          end as starts_island
      from __flagged
  )
  select *,
      sum(starts_island) over (
          partition by {{ partition_by }} order by {{ order_by }}
          rows between unbounded preceding and current row
      ) as island_id
  from __marked
  where in_state
{%- endmacro %}

{#
  One row per episode of positions (from int_position_segments) matching `condition`
  for at least `min_minutes`. Used by C01, C02, C03, C12 and C15.
#}
{% macro position_episodes(condition, min_minutes, extra_having='true') -%}
  with __segments as (
      select * from {{ ref('int_position_segments') }}
  ),
  __episodes as (
      {{ islands('__segments', 'mmsi', 'observed_at', condition,
                 'dt_seconds > ' ~ var('episode_max_gap_seconds')) }}
  )
  select
      mmsi,
      island_id,
      min(observed_at) as started_at,
      max(observed_at) as ended_at,
      ({{ epoch_seconds('max(observed_at)') }} - {{ epoch_seconds('min(observed_at)') }}) / 60.0
          as duration_minutes,
      avg(latitude) as latitude,
      avg(longitude) as longitude,
      max(zone_id) as zone_id,
      count(*) as positions,
      avg(sog_knots) as avg_sog_knots,
      min(nearest_port_distance_km) as min_port_distance_km,
      max(nearest_port_locode) as nearest_port_locode,
      max(destination_locode) as destination_locode,
      sum(case when navigational_status = 5 then 1 else 0 end) as moored_positions,
      sum(case when navigational_status = 1 then 1 else 0 end) as anchored_positions
  from __episodes
  group by mmsi, island_id
  having ({{ epoch_seconds('max(observed_at)') }} - {{ epoch_seconds('min(observed_at)') }}) / 60.0
         >= {{ min_minutes }}
     and ({{ extra_having }})
{%- endmacro %}

{#
  One row per episode of consecutive time windows where a pair of vessels (from
  int_vessel_pairs) matches `condition` for at least `min_minutes`. Used by C08, C09, E2.
#}
{% macro pair_episodes(condition, min_minutes, extra_having='true') -%}
  {%- set bucket = var('encounter_bucket_minutes') -%}
  with __pairs as (
      select * from {{ ref('int_vessel_pairs') }}
  ),
  __episodes as (
      {{ islands('__pairs', 'mmsi, other_mmsi', 'bucket_start', condition,
                 'minutes_since_prev > ' ~ bucket) }}
  )
  select
      mmsi,
      other_mmsi,
      island_id,
      min(bucket_start) as started_at,
      {{ add_minutes('max(bucket_start)', bucket) }} as ended_at,
      ({{ epoch_seconds('max(bucket_start)') }} - {{ epoch_seconds('min(bucket_start)') }}) / 60.0
          + {{ bucket }} as duration_minutes,
      avg(latitude) as latitude,
      avg(longitude) as longitude,
      max(zone_id) as zone_id,
      min(distance_m) as min_distance_m,
      max(pair_max_sog_knots) as max_sog_knots,
      min(min_port_distance_km) as min_port_distance_km
  from __episodes
  group by mmsi, other_mmsi, island_id
  having ({{ epoch_seconds('max(bucket_start)') }} - {{ epoch_seconds('min(bucket_start)') }}) / 60.0
         + {{ bucket }} >= {{ min_minutes }}
     and ({{ extra_having }})
{%- endmacro %}
