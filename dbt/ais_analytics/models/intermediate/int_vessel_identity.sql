-- Identités déclarées (MMSI, IMO, nom) avec première et dernière observation : base de C13,
-- beaucoup plus petite que l'historique des positions.
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key=['mmsi', 'imo', 'vessel_name_key'],
    indexes=[{'columns': ['imo']}, {'columns': ['mmsi']}],
) }}

with new_identities as (
    select
        mmsi, imo, vessel_name, coalesce(vessel_name, '') as vessel_name_key,
        min(observed_at) as first_seen, max(observed_at) as last_seen,
        max(processed_at) as source_processed_at
    from {{ ref('stg_vessel_position_events') }}
    where imo is not null
    {%- if is_incremental() %}
      and processed_at > {{ watermark('source_processed_at') }}
    {%- endif %}
    group by mmsi, imo, vessel_name
)

select
    n.mmsi, n.imo, n.vessel_name, n.vessel_name_key,
    {% if is_incremental() %}least(n.first_seen, coalesce(t.first_seen, n.first_seen)){% else %}n.first_seen{% endif %} as first_seen,
    {% if is_incremental() %}greatest(n.last_seen, coalesce(t.last_seen, n.last_seen)){% else %}n.last_seen{% endif %} as last_seen,
    n.source_processed_at
from new_identities n
{%- if is_incremental() %}
left join {{ this }} t
  on t.mmsi = n.mmsi and t.imo = n.imo and t.vessel_name_key = n.vessel_name_key
{%- endif %}
