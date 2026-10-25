-- C05 Changement brutal de vitesse : |ΔSOG| ≥ 5 nd en moins de 1 min.
{{ episode_config() }}
select
    event_id,
    mmsi, prev_observed_at as started_at, observed_at as ended_at, latitude, longitude, zone_id,
    delta_sog_knots, dt_seconds, prev_sog_knots, sog_knots
from {{ ref('int_position_segments') }}
where {% if is_incremental() %}observed_at >= {{ reprocess_start() }} and {% endif %}dt_seconds > 0
  and dt_seconds <= {{ var('c05_max_seconds') }}
  and delta_sog_knots >= {{ var('c05_sog_delta_knots') }}
