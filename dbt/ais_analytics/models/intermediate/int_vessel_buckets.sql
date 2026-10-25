-- Positions agrégées par navire et par fenêtre (encounter_bucket_minutes), pour comparer les
-- navires entre eux sans tester toutes les paires de positions (C08, C09, E2).
-- Incrémental : les fenêtres de la période glissante sont recalculées.
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='bucket_start',
    incremental_predicates=[reprocess_predicate('bucket_start')],
    cluster_by=['to_date(bucket_start)'],
    indexes=[
      {'columns': ['bucket_start', 'mmsi'], 'unique': true},
      {'columns': ['bucket_start'], 'type': 'brin'},
    ],
) }}

select
    mmsi,
    {{ time_bucket('observed_at', var('encounter_bucket_minutes')) }} as bucket_start,
    avg(latitude) as latitude,
    avg(longitude) as longitude,
    max(sog_knots) as max_sog_knots,
    min(nearest_port_distance_km) as min_port_distance_km,
    max(zone_id) as zone_id,
    max(vessel_type) as vessel_type,
    count(*) as positions
from {{ ref('int_position_segments') }}
{%- if is_incremental() %}
where observed_at >= {{ reprocess_start() }}
{%- endif %}
group by mmsi, {{ time_bucket('observed_at', var('encounter_bucket_minutes')) }}
