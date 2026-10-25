{{ config(materialized='table') }}

with latest as (
    select max(observed_at) as max_observed_at
    from {{ ref('fct_vessel_position') }}
)
select
    current_timestamp as generated_at,
    count(distinct case when p.observed_at >= {{ minutes_ago(15) }} then p.mmsi end) as active_vessels,
    avg(case when p.observed_at >= {{ minutes_ago(15) }} then p.sog_knots end) as average_speed_knots,
    count(distinct case when p.observed_at >= {{ minutes_ago(15) }} then p.mmsi end) as vessels_with_positions,
    extract(epoch from (current_timestamp - latest.max_observed_at)) as freshness_seconds
from {{ ref('fct_vessel_position') }} p
cross join latest
group by latest.max_observed_at
