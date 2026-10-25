-- S06 Escales détectées (C15), avec la provenance (escale précédente du navire).
select
    md5(cast(c.mmsi as varchar(20)) || '|' || c.port_locode || '|' || cast(c.started_at as varchar(40)))
        as port_call_id,
    c.mmsi,
    v.vessel_name,
    v.vessel_type_group,
    c.port_locode,
    p.port_name,
    c.started_at as arrival_at,
    c.ended_at as departure_at,
    c.duration_minutes,
    c.berth_state,
    lag(c.port_locode) over (partition by c.mmsi order by c.started_at) as previous_port_locode
from {{ ref('c15_port_calls') }} c
left join {{ ref('ports') }} p on p.locode = c.port_locode
left join {{ ref('dim_vessel') }} v on v.mmsi = c.mmsi
