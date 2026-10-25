{{ config(materialized='table') }}

-- Synthèse pour le tableau de bord : une seule ligne, même sans données.
select
    current_timestamp as generated_at,
    (select count(distinct mmsi) from {{ ref('stg_vessel_position_events') }}
      where observed_at >= {{ minutes_ago(var('dashboard_window_minutes')) }}) as active_vessels,
    (select coalesce(sum(active_vessels), 0) from {{ ref('mart_active_vessels') }}
      where window_label = '30min' and motion_state = 'en_mouvement') as moving_vessels,
    (select coalesce(sum(active_vessels), 0) from {{ ref('mart_active_vessels') }}
      where window_label = '30min' and motion_state = 'a_l_arret') as stopped_vessels,
    (select avg(vessel_avg_sog) from (
        select mmsi, avg(sog_knots) as vessel_avg_sog
        from {{ ref('stg_vessel_position_events') }}
        where observed_at >= {{ minutes_ago(var('dashboard_window_minutes')) }}
          and sog_knots > {{ var('moving_sog_knots') }}
        group by mmsi
    ) v) as average_speed_knots,
    (select count(distinct mmsi) from {{ ref('stg_vessel_position_events') }}
      where observed_at >= {{ minutes_ago(var('dashboard_window_minutes')) }}
        and destination is not null) as vessels_with_destination,
    (select sum(case when destination_status <> 'reconnue' then vessels else 0 end) * 1.0
            / nullif(sum(vessels), 0)
       from {{ ref('mart_destinations') }}) as destination_unknown_rate,  -- vide ou non reconnue
    (select {{ epoch_seconds('current_timestamp') }} - {{ epoch_seconds('max(observed_at)') }}
       from {{ ref('stg_vessel_position_events') }}) as freshness_seconds,
    (select count(*) from {{ ref('fct_anomaly_events') }}
      where started_at >= {{ hours_ago(24) }}) as anomaly_events_24h,
    (select count(*) from {{ ref('fct_kpi_events') }}
      where started_at >= {{ hours_ago(24) }}) as kpi_events_24h,
    (select count(distinct mmsi) from {{ ref('mart_risk_scores') }}
      where risk_level = 'orange') as vessels_orange,
    (select count(distinct mmsi) from {{ ref('mart_risk_scores') }}
      where risk_level = 'rouge') as vessels_red
