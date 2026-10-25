-- S05 ETA : écart entre l'ETA déclarée et l'ETA calculée (distance restante / vitesse moyenne
-- récente), par navire actif sur 24 h. Statut manquante / expirée / valide.
with recent_speed as (
    select s.mmsi, avg(s.sog_knots) as recent_speed_knots
    from {{ ref('int_position_segments') }} s
    join {{ ref('dim_vessel') }} v on v.mmsi = s.mmsi
    where s.sog_knots > {{ var('moving_sog_knots') }}
      and s.observed_at >= {{ add_minutes('v.last_observed_at', -60) }}
    group by s.mmsi
),

vessels as (
    select
        v.mmsi, v.vessel_name, v.vessel_type_group, v.destination, v.destination_locode,
        v.eta as declared_eta, v.last_observed_at, v.last_latitude, v.last_longitude,
        p.latitude as port_latitude, p.longitude as port_longitude,
        r.recent_speed_knots
    from {{ ref('dim_vessel') }} v
    left join {{ ref('ports') }} p on p.locode = v.destination_locode
    left join recent_speed r on r.mmsi = v.mmsi
    where v.last_observed_at >= {{ hours_ago(var('daily_window_hours')) }}
),

computed as (
    select
        *,
        case when port_latitude is not null then
            {{ haversine_nm('last_latitude', 'last_longitude', 'port_latitude', 'port_longitude') }}
        end as remaining_distance_nm
    from vessels
),

with_eta as (
    select
        *,
        case when remaining_distance_nm is not null and recent_speed_knots > 0 then
            {{ add_minutes('last_observed_at', 'remaining_distance_nm / recent_speed_knots * 60') }}
        end as computed_eta
    from computed
)

select
    mmsi, vessel_name, vessel_type_group, destination, destination_locode,
    declared_eta, computed_eta, remaining_distance_nm, recent_speed_knots,
    case when declared_eta is not null and computed_eta is not null then
        ({{ epoch_seconds('declared_eta') }} - {{ epoch_seconds('computed_eta') }}) / 3600.0
    end as eta_deviation_hours,
    case
        when declared_eta is null then 'manquante'
        when declared_eta < current_timestamp then 'expiree'
        else 'valide'
    end as eta_status,
    last_observed_at
from with_eta
