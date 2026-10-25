-- C13 Incohérence d'identité (règles du KPI-E6) :
--   imo_invalide     : clé de contrôle du numéro IMO fausse
--   noms_multiples   : plusieurs noms pour un même IMO sur la période
--   mmsi_multiples   : plusieurs MMSI pour un même IMO sur la période
--   mmsi_clone       : sauts de position (C07) répétés dans la journée, signe de deux
--                      émetteurs sous le même MMSI
-- Le pavillon étant déduit du MID, l'incohérence MID / pavillon déclaré n'est pas testable.
with identities as (
    select mmsi, imo, vessel_name, observed_at
    from {{ ref('stg_vessel_position_events') }}
    where observed_at >= {{ hours_ago(var('c13_identity_window_days') * 24) }}
),

per_imo as (
    select
        imo,
        count(distinct vessel_name) as names,
        count(distinct mmsi) as mmsis
    from identities
    where imo is not null
    group by imo
),

per_vessel as (
    select mmsi, imo, min(observed_at) as first_seen, max(observed_at) as last_seen
    from identities
    group by mmsi, imo
),

invalid_imo as (
    select mmsi, first_seen as started_at, last_seen as ended_at, 'imo_invalide' as reason,
           cast(imo as varchar(20)) as details
    from per_vessel
    where imo is not null
      and not (
          imo between 1000000 and 9999999
          and mod(
              cast(floor(imo / 1000000) as bigint) * 7
              + mod(cast(floor(imo / 100000) as bigint), 10) * 6
              + mod(cast(floor(imo / 10000) as bigint), 10) * 5
              + mod(cast(floor(imo / 1000) as bigint), 10) * 4
              + mod(cast(floor(imo / 100) as bigint), 10) * 3
              + mod(cast(floor(imo / 10) as bigint), 10) * 2,
              10
          ) = mod(imo, 10)
      )
),

shared_imo as (
    select v.mmsi, v.first_seen as started_at, v.last_seen as ended_at,
           case when i.names > 1 then 'noms_multiples' else 'mmsi_multiples' end as reason,
           'IMO ' || cast(v.imo as varchar(20)) || ' : ' || cast(i.names as varchar(10)) || ' noms, '
               || cast(i.mmsis as varchar(10)) || ' MMSI' as details
    from per_vessel v
    join per_imo i on i.imo = v.imo
    where i.names > 1 or i.mmsis > 1
),

cloned as (
    select mmsi, min(started_at) as started_at, max(ended_at) as ended_at, 'mmsi_clone' as reason,
           cast(count(*) as varchar(10)) || ' sauts de position dans la journée' as details
    from {{ ref('c07_position_jumps') }}
    group by mmsi, cast(ended_at as date)
    having count(*) >= {{ var('c13_repeated_c07_min') }}
)

select * from invalid_imo
union all
select * from shared_imo
union all
select * from cloned
