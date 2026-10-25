-- C08 Rencontre en mer : deux navires à < 500 m, SOG < 2 nd, pendant ≥ 30 min, à plus de
-- 10 km d'un port.
{{ episode_config(keys=['mmsi', 'other_mmsi']) }}
{{ pair_episodes(
    "distance_m <= " ~ var('c08_distance_m') ~ " and pair_max_sog_knots < " ~ var('c08_sog_max'),
    var('c08_min_minutes'),
    "min(min_port_distance_km) > " ~ var('c08_min_port_distance_km')
) }}
