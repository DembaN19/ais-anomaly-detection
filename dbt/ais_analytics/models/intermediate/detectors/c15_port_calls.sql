-- C15 Escale : dans le rayon d'un port du référentiel, SOG < 0,5 nd ou statut 5 « amarré »,
-- pendant ≥ 30 min. Le port de l'escale est le plus proche ; l'état (à quai / au mouillage)
-- vient du statut de navigation déclaré.
with calls as (
    {{ position_episodes(
        "in_port and (sog_knots <= " ~ var('c15_sog_max') ~ " or navigational_status = 5)",
        var('c15_min_minutes')
    ) }}
)

select
    mmsi,
    island_id,
    nearest_port_locode as port_locode,
    started_at as arrival_at,
    ended_at as departure_at,
    duration_minutes,
    latitude,
    longitude,
    case
        when moored_positions > 0 then 'a_quai'
        when anchored_positions > 0 then 'mouillage'
        else 'indetermine'
    end as berth_state
from calls
