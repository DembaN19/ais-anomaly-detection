-- Référentiel navires : dernières données statiques connues, pavillon (MID) et profil de
-- risque statique (KPI-E8). L'âge du navire n'est pas disponible en AIS : le critère
-- « pétrolier de 15 ans ou plus » n'est pas évalué. Table recalculée à chaque run à partir de
-- int_vessel_latest (une ligne par navire), pour suivre immédiatement les seeds de sanctions.
with identity as (
    select mmsi, count(*) as identity_issue_count
    from {{ ref('c13_identity_issues') }}
    group by mmsi
),

profiled as (
    select
        l.mmsi,
        l.imo,
        l.vessel_name,
        l.vessel_type,
        coalesce(l.vessel_type_group, 'inconnu') as vessel_type_group,
        l.flag_country,
        l.destination,
        d.destination_locode,
        coalesce(d.destination_status, 'vide') as destination_status,
        l.eta,
        l.draught_m,
        l.first_observed_at,
        l.last_observed_at,
        l.last_latitude,
        l.last_longitude,
        l.last_sog_knots,
        l.last_zone_id,
        foc.flag_country is not null as is_flag_of_convenience,
        exists (
            select 1 from {{ ref('sanctioned_vessels') }} sv
            where sv.imo = l.imo or sv.mmsi = l.mmsi
        ) as is_sanctioned,
        coalesce(i.identity_issue_count, 0) as identity_issue_count
    from {{ ref('int_vessel_latest') }} l
    left join {{ ref('int_destinations') }} d on d.destination = l.destination
    left join {{ ref('flags_of_convenience') }} foc on foc.flag_country = l.flag_country
    left join identity i on i.mmsi = l.mmsi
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
