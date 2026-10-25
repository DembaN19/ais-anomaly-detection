-- KPI d'anomalie par activité (KPI_metier.md §4.2–4.4), une ligne par événement.
-- Les KPI qui dépendent de zones métier (eez_zone_ids, fishing_regulated_zone_ids,
-- rebound_zone_ids, risk_zone_ids) ou de référentiels à remplir (sanctioned_vessels,
-- fishing_authorizations, ports.is_risk / is_sanctioned) restent vides tant que ces
-- paramètres ne sont pas renseignés. KPI-D4 (approche côtière) demande un trait de côte.
{%- set eez = var('eez_zone_ids') %}
{%- set regulated = var('fishing_regulated_zone_ids') %}
with anomalies as (
    select * from {{ ref('fct_anomaly_events') }}
),

vessels as (
    select * from {{ ref('dim_vessel') }}
),

fishing as (
    select * from anomalies where criterion_id = 'C10'
),

-- Pêche INN ------------------------------------------------------------------
p1 as (
    select 'KPI-P1' as kpi_id, 'peche_inn' as activity, mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id as source_criterion,
           'Pêche apparente en ZEE (contexte)' as details
    from fishing
    where {{ in_list('zone_id', eez) }}
),

p2 as (
    select 'KPI-P2', 'peche_inn', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Pêche apparente en zone réglementée'
    from fishing
    where {{ in_list('zone_id', regulated) }}
),

p3 as (
    select 'KPI-P3', 'peche_inn', f.mmsi, f.other_mmsi, f.started_at, f.ended_at,
           f.latitude, f.longitude, f.zone_id, f.criterion_id, 'Pêche sans autorisation connue'
    from fishing f
    left join vessels v on v.mmsi = f.mmsi
    where ({{ in_list('f.zone_id', eez) }} or {{ in_list('f.zone_id', regulated) }})
      and not exists (
          select 1 from {{ ref('fishing_authorizations') }} a
          where (a.mmsi = f.mmsi or a.imo = v.imo)
            and cast(f.started_at as date) between a.valid_from and a.valid_to
      )
),

p4 as (
    select 'KPI-P4', 'peche_inn', mmsi, cast(null as bigint), min(started_at), max(ended_at),
           avg(latitude), avg(longitude), max(zone_id), 'KPI-P2/P3',
           {{ fmt_num('sum(' ~ minutes_between('ended_at', 'started_at') ~ ')', 0) }}
               || ' min de pêche suspecte dans la journée'
    -- union (not union all): an episode both in a regulated zone and unauthorised counts once.
    from (
        select mmsi, started_at, ended_at, latitude, longitude, zone_id from p2
        union
        select mmsi, started_at, ended_at, latitude, longitude, zone_id from p3
    ) suspect
    group by mmsi, cast(started_at as date)
    having sum({{ minutes_between('ended_at', 'started_at') }}) >= {{ var('p4_min_minutes_per_day') }}
),

p5 as (
    select 'KPI-P5', 'peche_inn', a.mmsi, a.other_mmsi, a.started_at, a.ended_at,
           a.latitude, a.longitude, a.zone_id, a.criterion_id,
           'Transbordement impliquant un navire de pêche'
    from anomalies a
    left join vessels v1 on v1.mmsi = a.mmsi
    left join vessels v2 on v2.mmsi = a.other_mmsi
    where a.criterion_id = 'C09'
      and (v1.vessel_type = 30 or v2.vessel_type = 30)
),

p6 as (
    select 'KPI-P6', 'peche_inn', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Gap AIS en zone de pêche'
    from anomalies
    where criterion_id = 'C06'
      and ({{ in_list('zone_id', eez) }} or {{ in_list('zone_id', regulated) }})
),

-- Narcotrafic ----------------------------------------------------------------
d1 as (
    select 'KPI-D1', 'narcotrafic', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Rendez-vous en mer'
    from anomalies where criterion_id = 'C08'
),

d2 as (
    select 'KPI-D2', 'narcotrafic', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Transbordement suspect'
    from anomalies where criterion_id = 'C09'
),

d3 as (
    select 'KPI-D3', 'narcotrafic', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Loitering en zone de rebond'
    from anomalies
    where criterion_id = 'C03' and {{ in_list('zone_id', var('rebound_zone_ids')) }}
),

rendezvous as (
    select mmsi, started_at, ended_at from d1
    union all select other_mmsi, started_at, ended_at from d1
    union all select mmsi, started_at, ended_at from d2
    union all select other_mmsi, started_at, ended_at from d2
),

d5 as (
    select 'KPI-D5', 'narcotrafic', g.mmsi, g.other_mmsi, g.started_at, g.ended_at,
           g.latitude, g.longitude, g.zone_id, g.criterion_id, 'Gap AIS autour d''un rendez-vous'
    from anomalies g
    where g.criterion_id = 'C06'
      and exists (
          select 1 from rendezvous r
          where r.mmsi = g.mmsi
            and g.started_at <= {{ add_minutes('r.ended_at', var('d5_window_hours') * 60) }}
            and g.ended_at >= {{ add_minutes('r.started_at', -var('d5_window_hours') * 60) }}
      )
),

destination_changes as (
    select *
    from (
        select
            mmsi, observed_at, latitude, longitude, zone_id, in_port,
            {{ normalize_destination('destination') }} as destination_token,
            lag({{ normalize_destination('destination') }}) over (partition by mmsi order by observed_at)
                as prev_destination_token,
            lag(observed_at) over (partition by mmsi order by observed_at) as prev_observed_at
        from {{ ref('int_position_segments') }}
        where destination is not null
    ) d
    where prev_destination_token is not null
      and destination_token <> prev_destination_token
      and not in_port
),

d6 as (
    select 'KPI-D6', 'narcotrafic', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Trajectoire incohérente avec la destination'
    from anomalies where criterion_id = 'C12'
    union all
    select 'KPI-D6', 'narcotrafic', c.mmsi, null, c.prev_observed_at, c.observed_at,
           c.latitude, c.longitude, c.zone_id, 'destination',
           'Destination changée en mer : ' || c.prev_destination_token || ' -> ' || c.destination_token
    from destination_changes c
    where not exists (
        select 1 from {{ ref('c15_port_calls') }} pc
        where pc.mmsi = c.mmsi
          and pc.arrival_at <= c.observed_at
          and pc.departure_at >= c.prev_observed_at
    )
),

d7 as (
    select 'KPI-D7', 'narcotrafic', pc.mmsi, cast(null as bigint), pc.arrival_at, pc.departure_at,
           pc.latitude, pc.longitude, cast(null as varchar(80)), 'C15',
           'Escale récente dans un port à risque : ' || pc.port_locode
    from {{ ref('c15_port_calls') }} pc
    join {{ ref('ports') }} p on p.locode = pc.port_locode
    where p.is_risk
      and pc.arrival_at >= {{ hours_ago(var('provenance_window_days') * 24) }}
    union all
    select 'KPI-D7', 'narcotrafic', mmsi, null, min(observed_at), max(observed_at),
           avg(latitude), avg(longitude), max(zone_id), 'zone',
           'Passage en zone à risque'
    from {{ ref('int_position_segments') }}
    where {{ in_list('zone_id', var('risk_zone_ids')) }}
      and observed_at >= {{ hours_ago(var('provenance_window_days') * 24) }}
    group by mmsi, cast(observed_at as date)
),

-- Sanctions ------------------------------------------------------------------
e1 as (
    select 'KPI-E1', 'sanctions', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Transbordement en mer'
    from anomalies where criterion_id = 'C09'
),

e2 as (
    select 'KPI-E2', 'sanctions', c.mmsi, c.other_mmsi, c.started_at, c.ended_at,
           c.latitude, c.longitude, c.zone_id, 'colocation',
           'Co-localisation avec un navire sanctionné ('
               || {{ fmt_num('c.duration_minutes', 0) }} || ' min)'
    from {{ ref('colocation_episodes') }} c
    left join vessels v1 on v1.mmsi = c.mmsi
    left join vessels v2 on v2.mmsi = c.other_mmsi
    where v1.is_sanctioned or v2.is_sanctioned
),

e3 as (
    select 'KPI-E3', 'sanctions', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, 'Gap AIS prolongé'
    from anomalies
    where criterion_id = 'C06'
      and duration_minutes >= {{ var('c06_satellite_gap_hours') }} * 60
),

e4 as (
    select 'KPI-E4', 'sanctions', mmsi, cast(null as bigint), prev_jump_started_at, ended_at,
           latitude, longitude, zone_id, 'C07', 'Deux positions incohérentes consécutives'
    from {{ ref('c07_position_jumps') }}
    where prev_jump_at = started_at
),

e5 as (
    select 'KPI-E5', 'sanctions', pc.mmsi, cast(null as bigint), pc.arrival_at, pc.departure_at,
           pc.latitude, pc.longitude, cast(null as varchar(80)), 'C15',
           'Escale dans un port sous sanctions : ' || pc.port_locode
    from {{ ref('c15_port_calls') }} pc
    join {{ ref('ports') }} p on p.locode = pc.port_locode
    where p.is_sanctioned
      and pc.duration_minutes >= {{ var('e5_min_minutes') }}
),

e6 as (
    select 'KPI-E6', 'sanctions', mmsi, other_mmsi, started_at, ended_at,
           latitude, longitude, zone_id, criterion_id, details
    from anomalies where criterion_id = 'C13'
),

e7 as (
    select 'KPI-E7', 'sanctions', d.mmsi, d.other_mmsi, d.started_at, d.ended_at,
           d.latitude, d.longitude, d.zone_id, d.criterion_id,
           d.details || case when exists (
               select 1 from e1
               where (e1.mmsi = d.mmsi or e1.other_mmsi = d.mmsi)
                 and e1.ended_at >= {{ add_minutes('d.started_at', -var('e7_reinforce_hours') * 60) }}
                 and e1.started_at <= {{ add_minutes('d.ended_at', var('e7_reinforce_hours') * 60) }}
           ) then ' (renforcé : transbordement à moins de 48 h)' else '' end
    from anomalies d
    where d.criterion_id = 'C14'
),

kpi_events as (
    select * from p1 union all select * from p2 union all select * from p3
    union all select * from p4 union all select * from p5 union all select * from p6
    union all select * from d1 union all select * from d2 union all select * from d3
    union all select * from d5 union all select * from d6 union all select * from d7
    union all select * from e1 union all select * from e2 union all select * from e3
    union all select * from e4 union all select * from e5 union all select * from e6
    union all select * from e7
)

select
    md5(
        kpi_id || '|' || cast(mmsi as varchar(20)) || '|' || coalesce(cast(other_mmsi as varchar(20)), '')
        || '|' || cast(started_at as varchar(40)) || '|' || coalesce(details, '')
    ) as kpi_event_id,
    kpi_id,
    activity,
    mmsi,
    other_mmsi,
    started_at,
    ended_at,
    latitude,
    longitude,
    zone_id,
    source_criterion,
    details
from kpi_events
