{% macro seconds_between(end_col, start_col) -%}
  {{ return(adapter.dispatch("seconds_between", "ais_analytics")(end_col, start_col)) }}
{%- endmacro %}

{% macro postgres__seconds_between(end_col, start_col) -%}
  extract(epoch from ({{ end_col }} - {{ start_col }}))
{%- endmacro %}

{% macro snowflake__seconds_between(end_col, start_col) -%}
  datediff('second', {{ start_col }}, {{ end_col }})
{%- endmacro %}

{% macro minutes_ago(minutes) -%}
  {{ return(adapter.dispatch("minutes_ago", "ais_analytics")(minutes)) }}
{%- endmacro %}

{% macro postgres__minutes_ago(minutes) -%}
  current_timestamp - interval '{{ minutes }} minutes'
{%- endmacro %}

{% macro snowflake__minutes_ago(minutes) -%}
  dateadd(minute, -{{ minutes }}, current_timestamp())
{%- endmacro %}
