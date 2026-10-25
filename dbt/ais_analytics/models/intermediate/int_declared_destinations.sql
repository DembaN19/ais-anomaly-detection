-- Libellés de destination distincts déjà vus : petite table append-only qui évite de relire
-- l'historique des positions pour reconstruire int_destinations.
{{ config(
    materialized='incremental',
    incremental_strategy='append',
    indexes=[{'columns': ['destination'], 'unique': true}],
) }}

select destination, min(observed_at) as first_seen, max(processed_at) as source_processed_at
from {{ ref('stg_vessel_position_events') }} s
where destination is not null
{%- if is_incremental() %}
  and processed_at > {{ watermark('source_processed_at') }}
  and not exists (select 1 from {{ this }} t where t.destination = s.destination)
{%- endif %}
group by destination
