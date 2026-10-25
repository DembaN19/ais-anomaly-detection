-- Référentiel navires : dernières données statiques connues, pavillon (MID) et profil de
-- risque statique (KPI-E8). L'âge du navire n'est pas disponible en AIS : le critère
-- « pétrolier de 15 ans ou plus » n'est pas évalué.
with positions as (
    select * from {{ ref('stg_vessel_position_events') }}
),

seen as (
    select mmsi, min(observed_at) as first_observed_at, max(observed_at) as last_observed_at
    from positions
    group by mmsi
),

last_position as (
    select mmsi, latitude, longitude, sog_knots, zone_id, flag_country
    from (
        select *, row_number() over (partition by mmsi order by observed_at desc) as rn
        from positions
    ) ranked
    where rn = 1
),

last_static as (
    select mmsi, imo, vessel_name, vessel_type, vessel_type_group, destination, eta, draught_m
    from (
        select *, row_number() over (partition by mmsi order by observed_at desc) as rn
        from positions
        where vessel_name is not null or vessel_type is not null or imo is not null
    ) ranked
    where rn = 1
),

identity as (
    select mmsi, count(*) as identity_issue_count
    from {{ ref('c13_identity_issues') }}
    group by mmsi
),

profiled as (
    select
        s.mmsi,
        st.imo,
        st.vessel_name,
        st.vessel_type,
        coalesce(st.vessel_type_group, 'inconnu') as vessel_type_group,
        lp.flag_country,
        st.destination,
        d.destination_locode,
        coalesce(d.destination_status, 'vide') as destination_status,
        st.eta,
        st.draught_m,
        s.first_observed_at,
        s.last_observed_at,
        lp.latitude as last_latitude,
        lp.longitude as last_longitude,
        lp.sog_knots as last_sog_knots,
        lp.zone_id as last_zone_id,
        foc.flag_country is not null as is_flag_of_convenience,
        exists (
            select 1 from {{ ref('sanctioned_vessels') }} sv
            where sv.imo = st.imo or sv.mmsi = s.mmsi
        ) as is_sanctioned,
        coalesce(i.identity_issue_count, 0) as identity_issue_count
    from seen s
    left join last_position lp on lp.mmsi = s.mmsi
    left join last_static st on st.mmsi = s.mmsi
    left join {{ ref('int_destinations') }} d on d.destination = st.destination
    left join {{ ref('flags_of_convenience') }} foc on foc.flag_country = lp.flag_country
    left join identity i on i.mmsi = s.mmsi
)

select
    *,
    -- KPI-E8 : navire sanctionné (1), pavillon de complaisance (0,5), identité instable (0,5)
    least(
        1.0,
        case when is_sanctioned then 1.0 else 0 end
        + case when is_flag_of_convenience then 0.5 else 0 end
        + case when identity_issue_count > 0 then 0.5 else 0 end
    ) as profile_score,
    1 + least(
        1.0,
        case when is_sanctioned then 1.0 else 0 end
        + case when is_flag_of_convenience then 0.5 else 0 end
        + case when identity_issue_count > 0 then 0.5 else 0 end
    ) as coef_profil
from profiled
