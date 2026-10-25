-- S03 Densité : navires et positions par maille régulière (grid_cell_deg) et par jour.
-- Remplace le maillage H3 de KPI_metier.md (extension H3 absente de PostgreSQL).
{{ bucket_aggregate_config('observed_date', align='day') }}

select
    cast(observed_at as date) as observed_date,
    floor(latitude / {{ var('grid_cell_deg') }}) * {{ var('grid_cell_deg') }} as cell_latitude,
    floor(longitude / {{ var('grid_cell_deg') }}) * {{ var('grid_cell_deg') }} as cell_longitude,
    count(distinct mmsi) as vessels,
    count(*) as positions
from {{ ref('stg_vessel_position_events') }}
where {{ in_reprocess_window('observed_at', 'day') }}
group by 1, 2, 3
