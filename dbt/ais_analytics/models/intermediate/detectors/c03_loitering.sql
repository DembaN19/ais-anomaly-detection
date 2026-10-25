-- C03 Loitering : navigation lente (SOG moyen < 2 nd) pendant ≥ 2 h, loin de la côte.
-- Sans trait de côte, la distance à la côte est approchée par la distance au port le plus
-- proche du référentiel (> 20 NM) : à remplacer dès qu'un trait de côte est chargé.
{{ episode_config() }}
{{ position_episodes(
    "sog_knots < " ~ var('c03_sog_avg_max') ~ " and not in_port",
    var('c03_min_minutes'),
    "avg(sog_knots) < " ~ var('c03_sog_avg_max') ~ " and min(nearest_port_distance_km) > " ~ var('c03_min_distance_nm') ~ " * 1.852"
) }}
