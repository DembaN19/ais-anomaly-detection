-- Trajectoires reconstruites (§3.1, étape 4) : chaque position avec la précédente du même
-- navire, la cinématique entre les deux et l'enrichissement géographique (port le plus
-- proche, destination). Base de tous les détecteurs C01–C15.
--
-- Incrémental : pour chaque navire ayant de nouvelles positions dans silver, toutes ses
-- positions à partir de la plus ancienne nouvelle sont recalculées, avec la dernière position
-- antérieure comme contexte (exact même si des positions arrivent en retard).
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key='event_id',
    cluster_by=['to_date(observed_at)', 'mmsi'],
    indexes=[
      {'columns': ['event_id'], 'unique': true},
      {'columns': ['mmsi', 'observed_at']},
      {'columns': ['observed_at'], 'type': 'brin'},
      {'columns': ['processed_at'], 'type': 'brin'},
    ],
) }}

with all_positions as (
    select * from {{ ref('stg_vessel_position_events') }}
),

{% if is_incremental() %}
recompute_from as (
    select mmsi, min(observed_at) as from_observed_at
    from all_positions
    where processed_at > {{ watermark('source_processed_at') }}
    group by mmsi
),

context as (
    select event_id
    from (
        select
            p.event_id,
            row_number() over (partition by p.mmsi order by p.observed_at desc) as rn
        from all_positions p
        join recompute_from r on r.mmsi = p.mmsi and p.observed_at < r.from_observed_at
    ) ranked
    where rn = 1
),

positions as (
    select p.*, false as is_context
    from all_positions p
    join recompute_from r on r.mmsi = p.mmsi and p.observed_at >= r.from_observed_at
    union all
    select p.*, true as is_context
    from all_positions p
    join context c on c.event_id = p.event_id
),
{% else %}
positions as (
    select *, false as is_context from all_positions
),
{% endif %}

nearest_port as (
    select event_id, locode, radius_km, distance_km
    from (
        select
            pos.event_id,
            po.locode,
            po.radius_km,
            {{ haversine_km('pos.latitude', 'pos.longitude', 'po.latitude', 'po.longitude') }}
                as distance_km,
            row_number() over (
                partition by pos.event_id
                order by {{ haversine_km('pos.latitude', 'pos.longitude', 'po.latitude', 'po.longitude') }}
            ) as rn
        from positions pos
        cross join {{ ref('ports') }} po
        where not pos.is_context
    ) ranked
    where rn = 1
),

with_previous as (
    select
        pos.*,
        np.locode as nearest_port_locode,
        np.distance_km as nearest_port_distance_km,
        coalesce(np.distance_km <= np.radius_km, false) as in_port,
        d.destination_locode,
        d.destination_latitude,
        d.destination_longitude,
        lag(pos.observed_at) over (partition by pos.mmsi order by pos.observed_at) as prev_observed_at,
        lag(pos.latitude) over (partition by pos.mmsi order by pos.observed_at) as prev_latitude,
        lag(pos.longitude) over (partition by pos.mmsi order by pos.observed_at) as prev_longitude,
        lag(pos.sog_knots) over (partition by pos.mmsi order by pos.observed_at) as prev_sog_knots,
        lag(pos.cog_deg) over (partition by pos.mmsi order by pos.observed_at) as prev_cog_deg,
        lag(pos.zone_id) over (partition by pos.mmsi order by pos.observed_at) as prev_zone_id
    from positions pos
    left join nearest_port np on np.event_id = pos.event_id
    left join {{ ref('int_destinations') }} d on d.destination = pos.destination
),

kinematics as (
    select
        *,
        cast({{ epoch_seconds('observed_at') }} - {{ epoch_seconds('prev_observed_at') }} as double precision)
            as dt_seconds,
        {{ haversine_nm('prev_latitude', 'prev_longitude', 'latitude', 'longitude') }} as distance_nm,
        abs(sog_knots - prev_sog_knots) as delta_sog_knots,
        {{ angle_diff_deg('cog_deg', 'prev_cog_deg') }} as delta_cog_deg,
        case when destination_latitude is not null then
            {{ bearing_deg('latitude', 'longitude', 'destination_latitude', 'destination_longitude') }}
        end as bearing_to_destination_deg
    from with_previous
)

select
    event_id, source, observed_at, ingested_at, mmsi, mid, latitude, longitude,
    sog_knots, cog_deg, heading_deg, zone_id, payload,
    imo, vessel_name, vessel_type, destination, eta, navigational_status, draught_m,
    vessel_type_group, flag_country,
    nearest_port_locode, nearest_port_distance_km, in_port,
    destination_locode, destination_latitude, destination_longitude,
    prev_observed_at, prev_latitude, prev_longitude, prev_sog_knots, prev_cog_deg, prev_zone_id,
    dt_seconds, distance_nm, delta_sog_knots, delta_cog_deg, bearing_to_destination_deg,
    case when dt_seconds > 0 then distance_nm / (dt_seconds / 3600.0) end as apparent_speed_knots,
    case when bearing_to_destination_deg is not null and cog_deg is not null then
        {{ angle_diff_deg('cog_deg', 'bearing_to_destination_deg') }}
    end as course_offset_deg,
    processed_at as source_processed_at,
    current_timestamp as processed_at
from kinematics
where not is_context
