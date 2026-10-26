{#
  Incremental helpers.

  reprocess_start(): lower bound of the rolling window recomputed on incremental runs,
  run_started_at - incremental_reprocess_hours, aligned on the hour (or the day) so that
  10/20-min and hourly buckets are never cut. Rendered as a literal at compile time: the
  SELECT and the DELETE of a delete+insert run see exactly the same bound.
#}
{% macro reprocess_start(align='hour') -%}
  {%- set start = (run_started_at - modules.datetime.timedelta(hours=var('incremental_reprocess_hours')))
                  .replace(minute=0, second=0, microsecond=0) -%}
  {%- if align == 'day' -%}
    {#- A date, compared with dates on both sides: a day must be recomputed whole (or its
        stored row would not be deleted), and a date/timestamptz comparison would depend on
        the session time zone. -#}
  cast('{{ start.strftime("%Y-%m-%d") }}' as date)
  {%- else -%}
  cast('{{ start.strftime("%Y-%m-%d %H:%M:%S") }}+00' as timestamp with time zone)
  {%- endif -%}
{%- endmacro %}

{# delete+insert predicate: only rows of the rolling window are replaced. #}
{% macro reprocess_predicate(column, align='hour') -%}
  {{ return("DBT_INTERNAL_DEST." ~ column ~ " >= " ~ reprocess_start(align)) }}
{%- endmacro %}

{# Highest value of `column` already loaded in this model. A table built by an older version
   of the model may not have the column yet (it is added after this query by
   on_schema_change): everything is then reprocessed. #}
{% macro watermark(column) -%}
  {%- set existing = adapter.get_columns_in_relation(this) | map(attribute='name') | map('lower') | list -%}
  {%- if column | lower in existing -%}
  (select coalesce(max({{ column }}), cast('1900-01-01 00:00:00+00' as timestamp with time zone))
   from {{ this }})
  {%- else -%}
  cast('1900-01-01 00:00:00+00' as timestamp with time zone)
  {%- endif -%}
{%- endmacro %}

{# Incremental config of time-bucketed aggregates: the buckets of the rolling window are
   deleted and recomputed whole. #}
{% macro bucket_aggregate_config(time_col, align='hour', extra_keys=[]) -%}
  {{ config(
      materialized='incremental',
      incremental_strategy='delete+insert',
      unique_key=time_col,
      incremental_predicates=[reprocess_predicate(time_col, align)],
      cluster_by=['to_date(' ~ time_col ~ ')'],
      indexes=[{'columns': [time_col] + extra_keys}],
  ) }}
{%- endmacro %}

{# `where` filter restricting an aggregate's input to its rolling window. #}
{% macro in_reprocess_window(col, align='hour') -%}
  {%- if not is_incremental() -%} true
  {%- elif align == 'day' -%} cast({{ col }} as date) >= {{ reprocess_start('day') }}
  {%- else -%} {{ col }} >= {{ reprocess_start(align) }}
  {%- endif -%}
{%- endmacro %}
