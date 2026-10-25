-- C06 Gap AIS : aucune position pendant ≥ 6 h (seuil terrestre, la source aisstream étant
-- terrestre). La position et la zone sont celles du dernier message avant la coupure.
-- Sans carte de couverture, une coupure volontaire ne se distingue pas d'un trou de réception.
select
    mmsi,
    prev_observed_at as started_at,
    observed_at as ended_at,
    dt_seconds / 3600.0 as gap_hours,
    prev_latitude as latitude,
    prev_longitude as longitude,
    prev_zone_id as zone_id,
    latitude as resumed_latitude,
    longitude as resumed_longitude,
    distance_nm
from {{ ref('int_position_segments') }}
where dt_seconds >= {{ var('c06_gap_hours') }} * 3600
