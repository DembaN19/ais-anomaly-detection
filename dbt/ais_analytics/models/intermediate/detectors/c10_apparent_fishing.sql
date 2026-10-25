-- C10 Pêche apparente : sur une fenêtre de 20 min, ≥ 5 positions entre 2 et 5 nd avec des
-- virages répétés (variation moyenne du COG ≥ 15° entre positions), ou statut 7 « en pêche ».
-- La variation moyenne du COG remplace la « forte variabilité » : seuil à calibrer (§5.1).
{%- set window = var('c10_window_minutes') %}
{{ episode_config() }}
with segments as (
    {{ episode_scope(ref('int_position_segments'), ['mmsi'], 'observed_at', 3 * window) }}
),

windows as (
    select
        mmsi,
        {{ time_bucket('observed_at', window) }} as bucket_start,
        count(*) as positions,
        min(sog_knots) as min_sog_knots,
        max(sog_knots) as max_sog_knots,
        avg(delta_cog_deg) as mean_turn_deg,
        max(case when navigational_status = 7 then 1 else 0 end) as declared_fishing,
        avg(latitude) as latitude,
        avg(longitude) as longitude,
        max(zone_id) as zone_id
    from segments
    group by mmsi, {{ time_bucket('observed_at', window) }}
),

sequenced as (
    select
        *,
        ({{ epoch_seconds('bucket_start') }}
         - {{ epoch_seconds('lag(bucket_start) over (partition by mmsi order by bucket_start)') }}
        ) / 60.0 as minutes_since_prev
    from windows
),

episodes as (
    {{ islands(
        'sequenced', 'mmsi', 'bucket_start',
        "(positions >= " ~ var('c10_min_positions')
            ~ " and min_sog_knots >= " ~ var('c10_sog_min')
            ~ " and max_sog_knots <= " ~ var('c10_sog_max')
            ~ " and mean_turn_deg >= " ~ var('c10_mean_turn_deg') ~ ") or declared_fishing = 1",
        "minutes_since_prev > " ~ window
    ) }}
)

select
    mmsi,
    island_id,
    min(bucket_start) as started_at,
    {{ add_minutes('max(bucket_start)', window) }} as ended_at,
    ({{ epoch_seconds('max(bucket_start)') }} - {{ epoch_seconds('min(bucket_start)') }}) / 60.0
        + {{ window }} as duration_minutes,
    avg(latitude) as latitude,
    avg(longitude) as longitude,
    max(zone_id) as zone_id,
    sum(positions) as positions,
    max(declared_fishing) as declared_fishing
from episodes
group by mmsi, island_id
having {{ ends_in_window(add_minutes('max(bucket_start)', window)) }}
