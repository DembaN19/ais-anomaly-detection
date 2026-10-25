-- C01 Immobilisation : SOG ≤ 0,5 nd pendant ≥ 30 min, hors port et hors mouillage déclaré
-- (statuts 1 « au mouillage » et 5 « amarré »).
{{ episode_config() }}
{{ position_episodes(
    "sog_knots <= " ~ var('c01_sog_max') ~ " and not in_port and coalesce(navigational_status, -1) not in (1, 5)",
    var('c01_min_minutes')
) }}
