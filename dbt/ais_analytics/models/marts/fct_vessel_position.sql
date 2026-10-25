-- Fait position, 1:1 avec silver : append-only.
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    cluster_by=['to_date(observed_at)', 'mmsi'],
    indexes=[
      {'columns': ['event_id'], 'unique': true},
      {'columns': ['mmsi', 'observed_at']},
      {'columns': ['observed_at'], 'type': 'brin'},
    ],
) }}

select
    event_id,
    mmsi,
    observed_at,
    ingested_at,
    latitude,
    longitude,
    sog_knots,
    cog_deg,
    heading_deg,
    zone_id,
    date_trunc('hour', observed_at) as observed_hour,
    {{ seconds_between('ingested_at', 'observed_at') }} as ingestion_latency_seconds,
    processed_at as source_processed_at
from {{ ref('stg_vessel_position_events') }}
{%- if is_incremental() %}
where processed_at > {{ watermark('source_processed_at') }}
{%- endif %}
