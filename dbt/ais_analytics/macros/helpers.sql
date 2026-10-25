{# Text value of a key in the jsonb payload. #}
{% macro json_text(col, key) -%}
  {{ return(adapter.dispatch("json_text", "ais_analytics")(col, key)) }}
{%- endmacro %}
{% macro postgres__json_text(col, key) -%} ({{ col }} ->> '{{ key }}') {%- endmacro %}
{% macro snowflake__json_text(col, key) -%} ({{ col }}:{{ key }}::varchar) {%- endmacro %}

{% macro epoch_seconds(col) -%}
  {{ return(adapter.dispatch("epoch_seconds", "ais_analytics")(col)) }}
{%- endmacro %}
{% macro postgres__epoch_seconds(col) -%} extract(epoch from {{ col }}) {%- endmacro %}
{% macro snowflake__epoch_seconds(col) -%} date_part(epoch_second, {{ col }}) {%- endmacro %}

{# Start of the fixed-size time window containing col. #}
{% macro time_bucket(col, minutes) -%}
  {{ return(adapter.dispatch("time_bucket", "ais_analytics")(col, minutes)) }}
{%- endmacro %}
{% macro postgres__time_bucket(col, minutes) -%}
  to_timestamp(floor(extract(epoch from {{ col }}) / ({{ minutes }} * 60)) * ({{ minutes }} * 60))
{%- endmacro %}
{% macro snowflake__time_bucket(col, minutes) -%}
  time_slice({{ col }}, {{ minutes }}, 'MINUTE')
{%- endmacro %}

{% macro hours_ago(hours) -%}
  {{ return(adapter.dispatch("hours_ago", "ais_analytics")(hours)) }}
{%- endmacro %}
{% macro postgres__hours_ago(hours) -%} current_timestamp - interval '{{ hours }} hours' {%- endmacro %}
{% macro snowflake__hours_ago(hours) -%} dateadd(hour, -{{ hours }}, current_timestamp()) {%- endmacro %}

{% macro add_minutes(col, minutes) -%}
  {{ return(adapter.dispatch("add_minutes", "ais_analytics")(col, minutes)) }}
{%- endmacro %}
{% macro postgres__add_minutes(col, minutes) -%}
  ({{ col }} + ({{ minutes }}) * interval '1 minute')
{%- endmacro %}
{% macro snowflake__add_minutes(col, minutes) -%} dateadd(minute, {{ minutes }}, {{ col }}) {%- endmacro %}

{# AIS free-text destination -> comparable token: keeps the part after the last '>'
   ("EGPSD>DJJIB"), upper-cased, letters and digits only. #}
{% macro normalize_destination(col) -%}
  {{ return(adapter.dispatch("normalize_destination", "ais_analytics")(col)) }}
{%- endmacro %}
{% macro postgres__normalize_destination(col) -%}
  nullif(regexp_replace(upper(split_part({{ col }}, '>', -1)), '[^A-Z0-9]', '', 'g'), '')
{%- endmacro %}
{% macro snowflake__normalize_destination(col) -%}
  nullif(regexp_replace(upper(split_part({{ col }}, '>', -1)), '[^A-Z0-9]', ''), '')
{%- endmacro %}

{% macro string_agg_sorted(col, sep=', ') -%}
  {{ return(adapter.dispatch("string_agg_sorted", "ais_analytics")(col, sep)) }}
{%- endmacro %}
{% macro postgres__string_agg_sorted(col, sep) -%}
  string_agg({{ col }}, '{{ sep }}' order by {{ col }})
{%- endmacro %}
{% macro snowflake__string_agg_sorted(col, sep) -%}
  listagg({{ col }}, '{{ sep }}') within group (order by {{ col }})
{%- endmacro %}

{# `col in (...)` that stays valid SQL when the list (a dbt var) is empty. #}
{% macro in_list(col, items) -%}
  {%- if items | length == 0 -%} false
  {%- else -%} {{ col }} in ({% for item in items %}'{{ item }}'{% if not loop.last %}, {% endif %}{% endfor %})
  {%- endif -%}
{%- endmacro %}

{# AIS ship type code -> family used by the situation KPIs. #}
{% macro vessel_type_group(col) -%}
  case
    when {{ col }} = 30 then 'peche'
    when {{ col }} in (31, 32, 52) then 'remorquage'
    when {{ col }} = 35 then 'militaire'
    when {{ col }} in (36, 37) then 'plaisance'
    when {{ col }} between 40 and 49 then 'grande_vitesse'
    when {{ col }} between 50 and 59 then 'service'
    when {{ col }} between 60 and 69 then 'passagers'
    when {{ col }} between 70 and 79 then 'cargo'
    when {{ col }} between 80 and 89 then 'petrolier'
    when {{ col }} is null then 'inconnu'
    else 'autre'
  end
{%- endmacro %}
