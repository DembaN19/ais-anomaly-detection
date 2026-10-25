-- Co-localisation (base du KPI-E2) : deux navires à < 1 NM pendant ≥ 1 h, quelle que soit
-- leur vitesse.
{{ pair_episodes(
    "distance_m <= " ~ var('e2_distance_m'),
    var('e2_min_minutes')
) }}
