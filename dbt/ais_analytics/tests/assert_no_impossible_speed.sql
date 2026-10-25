select event_id, mmsi, sog_knots
from {{ ref('fct_vessel_position') }}
where sog_knots < 0
   or sog_knots > 102.2
