{{ config(
    materialized='incremental',
    incremental_strategy='append',
    cluster_by=['to_date(observed_at)', 'mmsi'],
    indexes=[
      {'columns': ['event_id'], 'unique': true},
      {'columns': ['mmsi', 'observed_at']},
      {'columns': ['observed_at'], 'type': 'brin'},
      {'columns': ['processed_at'], 'type': 'brin'},
    ],
) }}

-- Prétraitement commun (KPI_metier.md §3.1) : MMSI de navires (MID 201–775, ce qui écarte
-- stations de base, SAR, aides à la navigation et balises), positions valides, dédoublonnage
-- par event_id puis par message (même MMSI, horodatage et position), champs statiques et
-- dynamiques extraits du payload.
with source as (
    select
        event_id,
        source,
        observed_at,
        ingested_at,
        mmsi,
        cast(floor(mmsi / 1000000) as integer) as mid,
        latitude,
        longitude,
        sog_knots,
        cog_deg,
        heading_deg,
        zone_id,
        payload,
        cast(nullif({{ json_text('payload', 'imo') }}, '') as bigint) as imo,
        nullif({{ json_text('payload', 'vessel_name') }}, '') as vessel_name,
        cast(nullif({{ json_text('payload', 'vessel_type') }}, '') as integer) as vessel_type,
        nullif({{ json_text('payload', 'destination') }}, '') as destination,
        cast(nullif({{ json_text('payload', 'eta') }}, '') as timestamp with time zone) as eta,
        cast(nullif({{ json_text('payload', 'navigational_status') }}, '') as integer)
            as navigational_status,
        cast(nullif({{ json_text('payload', 'draught_m') }}, '') as double precision) as draught_m
    from {{ source('serving', 'vessel_position_events') }}
    where latitude between -90 and 90
      and longitude between -180 and 180
      and floor(mmsi / 1000000) between {{ var('mmsi_mid_min') }} and {{ var('mmsi_mid_max') }}
    {%- if is_incremental() %}
      -- Messages committed late by hot-state are caught by the lookback; the anti-joins
      -- below keep the table append-only.
      and ingested_at > {{ watermark('ingested_at') }} - interval '{{ var('ingestion_lookback_minutes') }} minutes'
    {%- endif %}
),

ranked as (
    select
        *,
        row_number() over (partition by event_id order by ingested_at desc) as rn_event,
        row_number() over (
            partition by mmsi, observed_at, latitude, longitude
            order by ingested_at, event_id
        ) as rn_message
    from source
)

select
    event_id, source, observed_at, ingested_at, mmsi, mid, latitude, longitude,
    sog_knots, cog_deg, heading_deg, zone_id, payload,
    imo, vessel_name, vessel_type, destination, eta, navigational_status, draught_m,
    current_timestamp as processed_at
from ranked r
where rn_event = 1
  and rn_message = 1
{%- if is_incremental() %}
  and not exists (select 1 from {{ this }} t where t.event_id = r.event_id)
  and not exists (
      select 1 from {{ this }} t
      where t.mmsi = r.mmsi and t.observed_at = r.observed_at
        and t.latitude = r.latitude and t.longitude = r.longitude
  )
{%- endif %}
