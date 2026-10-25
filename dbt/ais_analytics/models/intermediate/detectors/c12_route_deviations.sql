-- C12 Écart de route : cap (COG) à plus de 90° de la direction de la destination déclarée,
-- de façon persistante (≥ 2 h), en route (SOG > 2 nd) et hors port. Uniquement pour les
-- destinations reconnues dans le référentiel des ports. L'écart latéral à une route attendue
-- demande des routes de référence, non disponibles.
{{ episode_config() }}
{{ position_episodes(
    "destination_locode is not null and not in_port and sog_knots > " ~ var('c12_min_sog')
        ~ " and course_offset_deg > " ~ var('c12_course_offset_deg'),
    var('c12_min_minutes')
) }}
