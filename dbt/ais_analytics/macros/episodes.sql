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
  Rows of `relation` an episode model must (re)process.
  Full refresh: every row. Incremental: rows of the entities (`keys`) active since
  reprocess_start(), starting from the earliest of
    - the beginning of their episodes already stored and still open at that bound;
    - reprocess_start() - `lookback_minutes`: an episode not stored yet was shorter than its
      minimum duration at the previous run, so it started at most that long before the bound.
  An ongoing episode is thus recomputed whole and never cut. The model deletes its rows
  ending after reprocess_start() for those entities (see episode_config) and must only emit
  episodes ending after it (see ends_in_window).
#}
{% macro episode_scope(relation, keys, time_col, lookback_minutes=0) -%}
  {%- if is_incremental() -%}
  select s.*
  from {{ relation }} s
  join (
      select
          {% for k in keys %}a.{{ k }}, {% endfor %}
          least(
              {{ add_minutes(reprocess_start(), -lookback_minutes) }},
              coalesce(o.open_start, {{ reprocess_start() }})
          ) as recompute_from
      from (
          select distinct {{ keys | join(', ') }}
          from {{ relation }}
          where {{ time_col }} >= {{ reprocess_start() }}
      ) a
      left join (
          select {{ keys | join(', ') }}, min(started_at) as open_start
          from {{ this }}
          where ended_at >= {{ reprocess_start() }}
          group by {{ keys | join(', ') }}
      ) o on {% for k in keys %}o.{{ k }} = a.{{ k }}{% if not loop.last %} and {% endif %}{% endfor %}
  ) b
    on {% for k in keys %}b.{{ k }} = s.{{ k }} and {% endfor %}s.{{ time_col }} >= b.recompute_from
  {%- else -%}
  select * from {{ relation }}
  {%- endif -%}
{%- endmacro %}

{# `having` condition: on incremental runs, only episodes ending in the rolling window are
   emitted (the older ones are kept untouched in the table). #}
{% macro ends_in_window(ended_expr) -%}
  {%- if is_incremental() -%} {{ ended_expr }} >= {{ reprocess_start() }} {%- else -%} true {%- endif -%}
{%- endmacro %}

{#
  One row per episode of positions (from int_position_segments) matching `condition`
  for at least `min_minutes`. Used by C01, C02, C03, C12 and C15.
#}
{% macro position_episodes(condition, min_minutes, extra_having='true') -%}
  with __segments as (
      {{ episode_scope(ref('int_position_segments'), ['mmsi'], 'observed_at',
                       min_minutes + var('episode_max_gap_seconds') // 60) }}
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
     and {{ ends_in_window('max(observed_at)') }}
{%- endmacro %}

{#
  One row per episode of consecutive time windows where a pair of vessels (from
  int_vessel_pairs) matches `condition` for at least `min_minutes`. Used by C08, C09, E2.
#}
{% macro pair_episodes(condition, min_minutes, extra_having='true') -%}
  {%- set bucket = var('encounter_bucket_minutes') -%}
  with __scoped as (
      {{ episode_scope(ref('int_vessel_pairs'), ['mmsi', 'other_mmsi'], 'bucket_start',
                       min_minutes + 2 * bucket) }}
  ),
  __pairs as (
      select
          *,
          ({{ epoch_seconds('bucket_start') }}
           - {{ epoch_seconds('lag(bucket_start) over (partition by mmsi, other_mmsi order by bucket_start)') }}
          ) / 60.0 as minutes_since_prev
      from __scoped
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
     and {{ ends_in_window(add_minutes('max(bucket_start)', bucket)) }}
{%- endmacro %}

{#
  Incremental config shared by episode / event tables: delete+insert per entity (`keys`),
  restricted by `incremental_predicates` to the rows ending in the rolling window, so the
  history before reprocess_start() is never rewritten.
#}
{% macro episode_config(keys=['mmsi'], time_col='ended_at') -%}
  {{ config(
      materialized='incremental',
      incremental_strategy='delete+insert',
      unique_key=keys,
      incremental_predicates=[reprocess_predicate(time_col)],
      cluster_by=['to_date(' ~ time_col ~ ')'],
      indexes=[
        {'columns': keys + ['started_at']},
        {'columns': [time_col], 'type': 'brin'},
      ],
  ) }}
{%- endmacro %}
