{# MID kept by the §3.1 pre-processing (vessels only). #}
{% test mid_in_vessel_range(model, column_name) %}
select {{ column_name }}
from {{ model }}
where {{ column_name }} not between {{ var('mmsi_mid_min') }} and {{ var('mmsi_mid_max') }}
{% endtest %}
