-- C09 Transbordement suspect : deux navires à < 500 m, SOG < 1 nd, pendant ≥ 2 h, à plus de
-- 10 km d'un port.
{{ episode_config(keys=['mmsi', 'other_mmsi']) }}
{{ pair_episodes(
    "distance_m <= " ~ var('c08_distance_m') ~ " and pair_max_sog_knots < " ~ var('c09_sog_max'),
    var('c09_min_minutes'),
    "min(min_port_distance_km) > " ~ var('c08_min_port_distance_km')
) }}
