{{ config(materialized='table') }}

with ranked as (
    select
        mmsi, imo, vessel_name, vessel_type, destination, eta, observed_at,
        row_number() over (partition by mmsi order by observed_at desc) as rn
    from {{ source('serving', 'vessel_current') }}
)
select mmsi, imo, vessel_name, vessel_type, destination, eta,
       observed_at as last_observed_at
from ranked
where rn = 1
