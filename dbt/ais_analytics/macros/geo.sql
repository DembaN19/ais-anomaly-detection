{# Great-circle distance; inputs in degrees. #}
{% macro haversine_km(lat1, lon1, lat2, lon2) -%}
  (2 * 6371.0088 * asin(sqrt(
      power(sin(radians(({{ lat2 }}) - ({{ lat1 }})) / 2), 2)
      + cos(radians({{ lat1 }})) * cos(radians({{ lat2 }}))
        * power(sin(radians(({{ lon2 }}) - ({{ lon1 }})) / 2), 2)
  )))
{%- endmacro %}

{% macro haversine_nm(lat1, lon1, lat2, lon2) -%}
  ({{ haversine_km(lat1, lon1, lat2, lon2) }} / 1.852)
{%- endmacro %}

{# Initial bearing from point 1 to point 2, in [0, 360). #}
{% macro bearing_deg(lat1, lon1, lat2, lon2) -%}
  mod(cast(degrees(atan2(
      sin(radians(({{ lon2 }}) - ({{ lon1 }}))) * cos(radians({{ lat2 }})),
      cos(radians({{ lat1 }})) * sin(radians({{ lat2 }}))
        - sin(radians({{ lat1 }})) * cos(radians({{ lat2 }})) * cos(radians(({{ lon2 }}) - ({{ lon1 }})))
  )) + 360 as numeric), 360)
{%- endmacro %}

{# Smallest angle between two headings, in [0, 180]. #}
{% macro angle_diff_deg(a, b) -%}
  least(abs(({{ a }}) - ({{ b }})), 360 - abs(({{ a }}) - ({{ b }})))
{%- endmacro %}
