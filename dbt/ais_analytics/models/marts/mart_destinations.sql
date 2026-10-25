-- S04 Destinations : navires actifs sur 24 h par destination normalisée en UN/LOCODE, avec
-- le statut reconnue / non reconnue / vide pour calculer les taux.
select
    coalesce(destination_locode, 'INCONNU') as destination_locode,
    coalesce(p.port_name, 'Non reconnue') as destination_port_name,
    v.destination_status,
    count(*) as vessels
from {{ ref('dim_vessel') }} v
left join {{ ref('ports') }} p on p.locode = v.destination_locode
where v.last_observed_at >= {{ hours_ago(var('daily_window_hours')) }}
group by 1, 2, 3
