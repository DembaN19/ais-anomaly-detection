{# Number -> text rounded to `digits`, for human-readable event details. #}
{% macro fmt_num(col, digits=1) -%}
  cast(round(cast({{ col }} as numeric), {{ digits }}) as varchar(30))
{%- endmacro %}

{% macro minutes_between(end_col, start_col) -%}
  (({{ epoch_seconds(end_col) }} - {{ epoch_seconds(start_col) }}) / 60.0)
{%- endmacro %}
