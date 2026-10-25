-- S07 Qualité du flux par heure et par source : messages / min, part des messages écartés par
-- le prétraitement (MMSI invalides, doublons), navires sans message statique, délai de
-- réception. Les messages rejetés par hot-state (DLQ Kafka) n'arrivent pas en base et ne sont
-- pas comptés ici : voir la métrique Prometheus ais_events_failed_total.
{{ bucket_aggregate_config('observed_hour', extra_keys=['source']) }}

with raw as (
    select date_trunc('hour', observed_at) as observed_hour, source, count(*) as raw_messages
    from {{ source('serving', 'vessel_position_events') }}
    where {{ in_reprocess_window('observed_at') }}
    group by 1, 2
),

kept as (
    select
        date_trunc('hour', observed_at) as observed_hour,
        source,
        count(*) as messages,
        count(distinct mmsi) as vessels,
        avg({{ epoch_seconds('ingested_at') }} - {{ epoch_seconds('observed_at') }}) as avg_latency_seconds,
        percentile_cont(0.95) within group (
            order by {{ epoch_seconds('ingested_at') }} - {{ epoch_seconds('observed_at') }}
        ) as p95_latency_seconds
    from {{ ref('stg_vessel_position_events') }}
    where {{ in_reprocess_window('observed_at') }}
    group by 1, 2
),

static_coverage as (
    select observed_hour, source, count(*) as vessels_without_static
    from (
        select date_trunc('hour', observed_at) as observed_hour, source, mmsi
        from {{ ref('stg_vessel_position_events') }}
        where {{ in_reprocess_window('observed_at') }}
        group by 1, 2, 3
        having max(vessel_type) is null and max(vessel_name) is null
    ) v
    group by 1, 2
)

select
    r.observed_hour,
    r.source,
    r.raw_messages,
    coalesce(k.messages, 0) as messages,
    coalesce(k.messages, 0) / 60.0 as messages_per_minute,
    1 - coalesce(k.messages, 0) * 1.0 / r.raw_messages as filtered_rate,
    coalesce(k.vessels, 0) as vessels,
    coalesce(s.vessels_without_static, 0) as vessels_without_static,
    case when k.vessels > 0 then coalesce(s.vessels_without_static, 0) * 1.0 / k.vessels end
        as vessels_without_static_rate,
    k.avg_latency_seconds,
    k.p95_latency_seconds
from raw r
left join kept k on k.observed_hour = r.observed_hour and k.source = r.source
left join static_coverage s on s.observed_hour = r.observed_hour and s.source = r.source
