{# C07: the segment ending at `alias` is a position jump. #}
{% macro c07_is_jump(alias) -%}
    {{ alias }}.dt_seconds > 0
    and {{ alias }}.distance_nm >= {{ var('c07_min_distance_nm') }}
    and {{ alias }}.apparent_speed_knots > {{ var('c07_max_apparent_speed_knots') }}
{%- endmacro %}
