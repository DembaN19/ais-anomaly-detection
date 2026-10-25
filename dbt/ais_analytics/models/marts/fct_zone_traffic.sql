{{ bucket_aggregate_config('observed_hour', extra_keys=['zone_id']) }}

-- S03 Navires par zone : navires distincts et temps de présence cumulé par zone et par heure.
-- Le temps de présence somme les intervalles entre deux positions successives dans la même
-- zone (au plus episode_max_gap_seconds, au-delà le navire est considéré hors couverture).
select
    date_trunc('hour', observed_at) as observed_hour,
    zone_id,
    count(distinct mmsi) as active_vessels,
    avg(sog_knots) as average_speed_knots,
    sum(
        case
            when prev_zone_id = zone_id and dt_seconds <= {{ var('episode_max_gap_seconds') }}
            then dt_seconds
            else 0
        end
    ) / 3600.0 as presence_hours
from {{ ref('int_position_segments') }}
where zone_id is not null
  and {{ in_reprocess_window('observed_at') }}
group by 1, 2
