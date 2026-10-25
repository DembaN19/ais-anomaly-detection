-- C04 Changement brutal de cap : |ΔCOG| ≥ 30° en moins de 1 min, les deux positions à
-- plus de 2 nd (le COG n'est pas fiable à très faible vitesse).
{{ episode_config() }}
select
    event_id,
    mmsi, prev_observed_at as started_at, observed_at as ended_at, latitude, longitude, zone_id,
    delta_cog_deg, dt_seconds, sog_knots
from {{ ref('int_position_segments') }}
where {% if is_incremental() %}observed_at >= {{ reprocess_start() }} and {% endif %}dt_seconds > 0
  and dt_seconds <= {{ var('c04_max_seconds') }}
  and sog_knots > {{ var('c04_min_sog') }}
  and prev_sog_knots > {{ var('c04_min_sog') }}
  and delta_cog_deg >= {{ var('c04_cog_delta_deg') }}
