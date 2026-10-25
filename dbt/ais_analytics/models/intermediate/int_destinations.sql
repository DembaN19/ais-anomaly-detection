-- Destination déclarée -> port UN/LOCODE (S04). Reconnue si le texte normalisé est un alias
-- connu ou directement un LOCODE du référentiel des ports.
with raw as (
    select distinct destination
    from {{ ref('stg_vessel_position_events') }}
    where destination is not null
),

normalized as (
    select destination, {{ normalize_destination('destination') }} as destination_token
    from raw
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
