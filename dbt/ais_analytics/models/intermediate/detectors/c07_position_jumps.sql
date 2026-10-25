-- C07 Position incohérente : vitesse apparente entre deux positions > 30 nd, sur au moins
-- 1 NM pour ne pas prendre le bruit GPS pour un saut. « Position à terre » demande un trait
-- de côte, non disponible.
-- prev_jump_at / prev_jump_started_at décrivent le segment précédent du navire s'il est lui
-- aussi un saut (base de KPI-E4) ; la jointure sur le segment précédent reste exacte en
-- incrémental, même quand celui-ci est avant la fenêtre recalculée.
{{ episode_config() }}


with segments as (
    select * from {{ ref('int_position_segments') }}
)

select
    s.event_id,
    s.mmsi, s.prev_observed_at as started_at, s.observed_at as ended_at,
    s.latitude, s.longitude, s.zone_id,
    s.apparent_speed_knots, s.distance_nm, s.dt_seconds,
    p.observed_at as prev_jump_at,
    p.prev_observed_at as prev_jump_started_at
from segments s
left join segments p
  on p.mmsi = s.mmsi
 and p.observed_at = s.prev_observed_at
 and {{ c07_is_jump('p') }}
where {{ c07_is_jump('s') }}
{%- if is_incremental() %}
  and s.observed_at >= {{ reprocess_start() }}
{%- endif %}
