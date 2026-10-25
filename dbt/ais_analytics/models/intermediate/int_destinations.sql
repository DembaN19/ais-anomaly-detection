-- Destination déclarée -> port UN/LOCODE (S04). Reconnue si le texte normalisé est un alias
-- connu ou directement un LOCODE du référentiel des ports.
-- Dimension : reconstruite en entier à chaque run, pour suivre immédiatement les seeds
-- ports / port_aliases.
{{ config(materialized='table', indexes=[{'columns': ['destination'], 'unique': true}]) }}

with normalized as (
    select destination, {{ normalize_destination('destination') }} as destination_token
    from {{ ref('int_declared_destinations') }}
)

select
    n.destination,
    n.destination_token,
    p.locode as destination_locode,
    p.port_name as destination_port_name,
    p.latitude as destination_latitude,
    p.longitude as destination_longitude,
    case
        when n.destination_token is null then 'vide'
        when p.locode is not null then 'reconnue'
        else 'non_reconnue'
    end as destination_status
from normalized n
left join {{ ref('port_aliases') }} a on a.alias = n.destination_token
left join {{ ref('ports') }} p on p.locode = coalesce(a.locode, n.destination_token)
