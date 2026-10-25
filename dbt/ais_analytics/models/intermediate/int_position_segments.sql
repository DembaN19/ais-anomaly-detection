-- Trajectoires reconstruites (§3.1, étape 4) : chaque position avec la précédente du même
-- navire, la cinématique entre les deux et l'enrichissement géographique (port le plus
-- proche, destination). Base de tous les détecteurs C01–C15.
with positions as (
    select * from {{ ref('stg_vessel_position_events') }}
),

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
    *,
    case when dt_seconds > 0 then distance_nm / (dt_seconds / 3600.0) end as apparent_speed_knots,
    case when bearing_to_destination_deg is not null and cog_deg is not null then
        {{ angle_diff_deg('cog_deg', 'bearing_to_destination_deg') }}
    end as course_offset_deg
from kinematics
