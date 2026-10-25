-- C02 Dérive : SOG ≤ 1 nd pendant ≥ 2 h, hors port et hors mouillage déclaré.
-- « Moteur non utilisé » n'est pas observable en AIS : seule la vitesse est testée.
{{ episode_config() }}
{{ position_episodes(
    "sog_knots <= " ~ var('c02_sog_max') ~ " and not in_port and coalesce(navigational_status, -1) not in (1, 5)",
    var('c02_min_minutes')
) }}
