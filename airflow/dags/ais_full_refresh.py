from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="ais_full_refresh",
    start_date=datetime(2026, 1, 1),
    # Manual only: after an outage longer than incremental_reprocess_hours, a threshold
    # change or a ports / port_aliases seed change (docs/kpis/couverture-kpi-marts.md).
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["ais", "dbt"],
) as dag:
    BashOperator(
        task_id="dbt_build_full_refresh",
        bash_command=(
            "cd /opt/ais/dbt/ais_analytics && dbt build --full-refresh "
            "--profiles-dir /opt/ais/dbt/ais_analytics --target ${DBT_TARGET:-postgres}"
        ),
    )
