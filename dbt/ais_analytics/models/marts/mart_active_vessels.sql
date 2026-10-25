-- S01 Navires actifs : MMSI valides ayant émis sur la fenêtre (30 min temps réel, 24 h suivi
-- journalier), selon leur dernière position. Une ligne par navire et par fenêtre est comptée
-- une seule fois : les comptes s'additionnent entre types, pavillons et états.
{%- set windows = [('30min', var('active_window_minutes')), ('24h', var('daily_window_hours') * 60)] %}
with latest as (
    {%- for label, minutes in windows %}
    select '{{ label }}' as window_label, mmsi, sog_knots, vessel_type_group, flag_country
    from (
        select *, row_number() over (partition by mmsi order by observed_at desc) as rn
        from {{ ref('stg_vessel_position_events') }}
        where observed_at >= {{ minutes_ago(minutes) }}
    ) ranked
    where rn = 1
    {%- if not loop.last %}
    union all
    {%- endif %}
    {%- endfor %}
)

select
    window_label,
    vessel_type_group,
    flag_country,
    case when sog_knots > {{ var('moving_sog_knots') }} then 'en_mouvement' else 'a_l_arret' end
        as motion_state,
    count(*) as active_vessels
from latest
group by 1, 2, 3, 4
