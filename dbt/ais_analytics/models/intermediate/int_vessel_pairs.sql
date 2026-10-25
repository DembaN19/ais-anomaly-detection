-- Paires de navires à moins de 1 NM (seuil E2, le plus large) dans la même fenêtre.
-- Le préfiltre en degrés évite de calculer la distance de toutes les paires.
with buckets as (
    select * from {{ ref('int_vessel_buckets') }}
),

pairs as (
    select
        a.bucket_start,
        a.mmsi,
        b.mmsi as other_mmsi,
        {{ haversine_km('a.latitude', 'a.longitude', 'b.latitude', 'b.longitude') }} * 1000 as distance_m,
        greatest(a.max_sog_knots, b.max_sog_knots) as pair_max_sog_knots,
        least(a.min_port_distance_km, b.min_port_distance_km) as min_port_distance_km,
        (a.latitude + b.latitude) / 2 as latitude,
        (a.longitude + b.longitude) / 2 as longitude,
        coalesce(a.zone_id, b.zone_id) as zone_id
    from buckets a
    join buckets b
      on b.bucket_start = a.bucket_start
     and a.mmsi < b.mmsi
     and abs(a.latitude - b.latitude) < 0.03
     and abs(a.longitude - b.longitude) < 0.03
)

select
    *,
    ({{ epoch_seconds('bucket_start') }}
     - {{ epoch_seconds('lag(bucket_start) over (partition by mmsi, other_mmsi order by bucket_start)') }}
    ) / 60.0 as minutes_since_prev
from pairs
where distance_m <= {{ var('e2_distance_m') }}
