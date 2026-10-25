from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="ais_transformations",
    start_date=datetime(2026, 1, 1),
    schedule="*/5 * * * *",
    catchup=False,
    max_active_runs=1,
    tags=["ais", "dbt"],
) as dag:
    dbt_build = BashOperator(
        task_id="dbt_build",
        bash_command=(
            "cd /opt/ais/dbt/ais_analytics && dbt build "
            "--profiles-dir /opt/ais/dbt/ais_analytics --target ${DBT_TARGET:-postgres}"
        ),
    )
