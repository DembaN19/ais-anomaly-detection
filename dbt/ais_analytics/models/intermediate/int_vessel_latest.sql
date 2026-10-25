-- Dernier état connu par navire : première / dernière observation, dernière position et
-- dernières données statiques. Évite à dim_vessel de relire tout l'historique.
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='mmsi',
    indexes=[{'columns': ['mmsi'], 'unique': true}, {'columns': ['last_observed_at'], 'type': 'brin'}],
) }}

with new_positions as (
    select *
    from {{ ref('stg_vessel_position_events') }}
    {%- if is_incremental() %}
    where processed_at > {{ watermark('source_processed_at') }}
    {%- endif %}
),

seen as (
    select mmsi, min(observed_at) as first_observed_at, max(observed_at) as last_observed_at,
           max(processed_at) as source_processed_at
    from new_positions
    group by mmsi
),

last_position as (
    select mmsi, observed_at, latitude, longitude, sog_knots, zone_id, flag_country
    from (
        select *, row_number() over (partition by mmsi order by observed_at desc) as rn
        from new_positions
    ) ranked
    where rn = 1
),

last_static as (
    select mmsi, observed_at, imo, vessel_name, vessel_type, vessel_type_group, destination, eta, draught_m
    from (
        select *, row_number() over (partition by mmsi order by observed_at desc) as rn
        from new_positions
        where vessel_name is not null or vessel_type is not null or imo is not null
    ) ranked
    where rn = 1
),

batch as (
    select
        s.mmsi, s.first_observed_at, s.last_observed_at, s.source_processed_at,
        lp.latitude as last_latitude, lp.longitude as last_longitude, lp.sog_knots as last_sog_knots,
        lp.zone_id as last_zone_id, lp.flag_country,
        st.observed_at as static_observed_at, st.imo, st.vessel_name, st.vessel_type,
        st.vessel_type_group, st.destination, st.eta, st.draught_m
    from seen s
    join last_position lp on lp.mmsi = s.mmsi
    left join last_static st on st.mmsi = s.mmsi
)

{% if is_incremental() %}
-- A late batch never overwrites a more recent known state.
select
    b.mmsi,
    least(b.first_observed_at, coalesce(t.first_observed_at, b.first_observed_at)) as first_observed_at,
    greatest(b.last_observed_at, coalesce(t.last_observed_at, b.last_observed_at)) as last_observed_at,
    b.source_processed_at,
    {%- for col in ['last_latitude', 'last_longitude', 'last_sog_knots', 'last_zone_id', 'flag_country'] %}
    case when t.mmsi is null or b.last_observed_at >= t.last_observed_at then b.{{ col }} else t.{{ col }} end
        as {{ col }},
    {%- endfor %}
    {%- set fresher = "b.static_observed_at is not null and (t.static_observed_at is null or b.static_observed_at >= t.static_observed_at)" %}
    case when {{ fresher }} then b.static_observed_at else t.static_observed_at end as static_observed_at,
    {%- for col in ['imo', 'vessel_name', 'vessel_type', 'vessel_type_group', 'destination', 'eta', 'draught_m'] %}
    case when {{ fresher }} then b.{{ col }} else t.{{ col }} end as {{ col }}{% if not loop.last %},{% endif %}
    {%- endfor %}
from batch b
left join {{ this }} t on t.mmsi = b.mmsi
{% else %}
select
    mmsi, first_observed_at, last_observed_at, source_processed_at,
    last_latitude, last_longitude, last_sog_knots, last_zone_id, flag_country,
    static_observed_at, imo, vessel_name, vessel_type, vessel_type_group, destination, eta, draught_m
from batch
{% endif %}
