-- Événements des critères communs C01–C15 (KPI_metier.md §3.2), une ligne par événement.
-- C11 (approche côtière hors port) n'est pas calculé : il demande un trait de côte.
-- Vue : les détecteurs sont incrémentaux, l'union reste toujours à jour sans recopie.
{{ config(materialized='view') }}

with events as (
    select 'C01' as criterion_id, 'Immobilisation' as criterion_label, mmsi,
           cast(null as bigint) as other_mmsi, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'SOG moyen ' || {{ fmt_num('avg_sog_knots', 2) }} || ' nd' as details
    from {{ ref('c01_immobilisation') }}

    union all
    select 'C02', 'Dérive', mmsi, null, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'SOG moyen ' || {{ fmt_num('avg_sog_knots', 2) }} || ' nd'
    from {{ ref('c02_derive') }}

    union all
    select 'C03', 'Loitering', mmsi, null, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'SOG moyen ' || {{ fmt_num('avg_sog_knots', 2) }} || ' nd, port le plus proche à '
               || {{ fmt_num('min_port_distance_km / 1.852', 0) }} || ' NM'
    from {{ ref('c03_loitering') }}

    union all
    select 'C04', 'Changement brutal de cap', mmsi, null, started_at, ended_at,
           {{ minutes_between('ended_at', 'started_at') }}, latitude, longitude, zone_id,
           'ΔCOG ' || {{ fmt_num('delta_cog_deg', 0) }} || '° en ' || {{ fmt_num('dt_seconds', 0) }} || ' s'
    from {{ ref('c04_course_changes') }}

    union all
    select 'C05', 'Changement brutal de vitesse', mmsi, null, started_at, ended_at,
           {{ minutes_between('ended_at', 'started_at') }}, latitude, longitude, zone_id,
           'SOG ' || {{ fmt_num('prev_sog_knots') }} || ' -> ' || {{ fmt_num('sog_knots') }}
               || ' nd en ' || {{ fmt_num('dt_seconds', 0) }} || ' s'
    from {{ ref('c05_speed_changes') }}

    union all
    select 'C06', 'Gap AIS', mmsi, null, started_at, ended_at, gap_hours * 60,
           latitude, longitude, zone_id,
           'Silence de ' || {{ fmt_num('gap_hours') }} || ' h, reprise à '
               || {{ fmt_num('distance_nm') }} || ' NM'
    from {{ ref('c06_ais_gaps') }}

    union all
    select 'C07', 'Position incohérente', mmsi, null, started_at, ended_at,
           {{ minutes_between('ended_at', 'started_at') }}, latitude, longitude, zone_id,
           'Vitesse apparente ' || {{ fmt_num('apparent_speed_knots', 0) }} || ' nd sur '
               || {{ fmt_num('distance_nm') }} || ' NM'
    from {{ ref('c07_position_jumps') }}

    union all
    select 'C08', 'Rencontre en mer', mmsi, other_mmsi, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'Distance min ' || {{ fmt_num('min_distance_m', 0) }} || ' m, SOG max '
               || {{ fmt_num('max_sog_knots') }} || ' nd'
    from {{ ref('c08_encounters') }}

    union all
    select 'C09', 'Transbordement suspect', mmsi, other_mmsi, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'Distance min ' || {{ fmt_num('min_distance_m', 0) }} || ' m, SOG max '
               || {{ fmt_num('max_sog_knots') }} || ' nd'
    from {{ ref('c09_transshipments') }}

    union all
    select 'C10', 'Pêche apparente', mmsi, null, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           cast(positions as varchar(10)) || ' positions'
               || case when declared_fishing = 1 then ', statut 7 déclaré' else '' end
    from {{ ref('c10_apparent_fishing') }}

    union all
    select 'C12', 'Écart de route', mmsi, null, started_at, ended_at, duration_minutes,
           latitude, longitude, zone_id,
           'Cap opposé à la destination ' || destination_locode
    from {{ ref('c12_route_deviations') }}

    union all
    select 'C13', 'Incohérence d''identité', mmsi, null, started_at, ended_at,
           {{ minutes_between('ended_at', 'started_at') }}, null, null, null,
           reason || ' : ' || details
    from {{ ref('c13_identity_issues') }}

    union all
    select 'C14', 'Tirant d''eau modifié sans escale', mmsi, null, started_at, ended_at,
           {{ minutes_between('ended_at', 'started_at') }}, latitude, longitude, zone_id,
           {{ fmt_num('prev_draught_m') }} || ' -> ' || {{ fmt_num('draught_m') }} || ' m'
    from {{ ref('c14_draught_changes') }}

    union all
    select 'C15', 'Escale', mmsi, null, started_at, ended_at, duration_minutes,
           latitude, longitude, null,
           port_locode || ' (' || berth_state || ')'
    from {{ ref('c15_port_calls') }}
)

select
    md5(
        criterion_id || '|' || cast(mmsi as varchar(20)) || '|' || coalesce(cast(other_mmsi as varchar(20)), '')
        || '|' || cast(started_at as varchar(40)) || '|' || coalesce(details, '')
    ) as anomaly_id,
    criterion_id,
    criterion_label,
    mmsi,
    other_mmsi,
    started_at,
    ended_at,
    duration_minutes,
    latitude,
    longitude,
    zone_id,
    details
from events
