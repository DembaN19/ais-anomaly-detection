-- C07 Position incohérente : vitesse apparente entre deux positions > 30 nd, sur au moins
-- 1 NM pour ne pas prendre le bruit GPS pour un saut. « Position à terre » demande un trait
-- de côte, non disponible.
select
    mmsi, prev_observed_at as started_at, observed_at as ended_at, latitude, longitude, zone_id,
    apparent_speed_knots, distance_nm, dt_seconds,
    lag(observed_at) over (partition by mmsi order by observed_at) as prev_jump_at,
    lag(prev_observed_at) over (partition by mmsi order by observed_at) as prev_jump_started_at
from {{ ref('int_position_segments') }}
where dt_seconds > 0
  and distance_nm >= {{ var('c07_min_distance_nm') }}
  and apparent_speed_knots > {{ var('c07_max_apparent_speed_knots') }}
