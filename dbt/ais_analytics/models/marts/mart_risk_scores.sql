-- Scores de risque par navire et par activité (KPI_metier.md §4.6) :
--   score = coef_zone × coef_profil × Σ(w_i × s_i) / Σ(w_i)
-- s_i = 1 si le KPI i a au moins un événement sur la fenêtre (score_window_days), 0 sinon.
-- Poids, coefficients et seuils d'alerte : variables dbt, à calibrer (§5.1).
{%- set catalog_rows = [] %}
{%- for activity, kpis in var('risk_weights').items() %}
  {%- for kpi_id, weight in kpis.items() %}
    {%- do catalog_rows.append("select '" ~ activity ~ "' as activity, '" ~ kpi_id ~ "' as kpi_id, "
                               ~ weight ~ " as weight") %}
  {%- endfor %}
{%- endfor %}
with catalog as (
    {{ catalog_rows | join('\n    union all\n    ') }}
),

window_events as (
    select mmsi, kpi_id
    from {{ ref('fct_kpi_events') }}
    where started_at >= {{ hours_ago(var('score_window_days') * 24) }}
    union all
    select other_mmsi, kpi_id
    from {{ ref('fct_kpi_events') }}
    where other_mmsi is not null
      and started_at >= {{ hours_ago(var('score_window_days') * 24) }}
),

kpi_counts as (
    select mmsi, kpi_id, count(*) as events
    from window_events
    group by mmsi, kpi_id
),

vessels as (
    select mmsi, coef_profil
    from {{ ref('dim_vessel') }}
    where last_observed_at >= {{ hours_ago(var('score_window_days') * 24) }}
),

zone_presence as (
    select distinct mmsi
    from {{ ref('stg_vessel_position_events') }}
    where {{ in_list('zone_id', var('sensitive_zone_ids')) }}
      and observed_at >= {{ hours_ago(var('score_window_days') * 24) }}
),

scored as (
    select
        v.mmsi,
        c.activity,
        max(v.coef_profil) as coef_profil,
        max(case when z.mmsi is not null then {{ var('coef_zone_sensitive') }} else 1.0 end) as coef_zone,
        sum(c.weight * case when k.events > 0 then 1 else 0 end) / sum(c.weight) as weighted_signal,
        coalesce(sum(k.events), 0) as kpi_events,
        {{ string_agg_sorted('case when k.events > 0 then c.kpi_id end') }} as contributing_kpis
    from vessels v
    cross join catalog c
    left join kpi_counts k on k.mmsi = v.mmsi and k.kpi_id = c.kpi_id
    left join zone_presence z on z.mmsi = v.mmsi
    group by v.mmsi, c.activity
)

select
    mmsi,
    activity,
    case activity
        when 'peche_inn' then 'KPI-P7'
        when 'narcotrafic' then 'KPI-D8'
        when 'sanctions' then 'KPI-E9'
    end as score_kpi_id,
    weighted_signal,
    coef_zone,
    coef_profil,
    coef_zone * coef_profil * weighted_signal as risk_score,
    case
        when coef_zone * coef_profil * weighted_signal >= {{ var('risk_level_red') }} then 'rouge'
        when coef_zone * coef_profil * weighted_signal >= {{ var('risk_level_orange') }} then 'orange'
        else 'vert'
    end as risk_level,
    kpi_events,
    contributing_kpis,
    current_timestamp as computed_at
from scored
