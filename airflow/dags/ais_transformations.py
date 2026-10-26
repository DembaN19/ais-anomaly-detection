from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

DBT = (
    "cd /opt/ais/dbt/ais_analytics && dbt {command} "
    "--profiles-dir /opt/ais/dbt/ais_analytics --target ${{DBT_TARGET:-postgres}}"
)

with DAG(
    dag_id="ais_transformations",
    start_date=datetime(2026, 1, 1),
    schedule="*/5 * * * *",
    catchup=False,
    max_active_runs=1,
    # The analytics schema feeds the dashboard: run as soon as the DAG is deployed.
    is_paused_upon_creation=False,
    tags=["ais", "dbt"],
) as dag:
    # Tables are built before tests run, so a failing data test does not hide the fact
    # that the dashboard tables were refreshed.
    dbt_run = BashOperator(
        task_id="dbt_run",
        bash_command=DBT.format(command="seed") + " && " + DBT.format(command="run"),
    )
    dbt_test = BashOperator(task_id="dbt_test", bash_command=DBT.format(command="test"))

    dbt_run >> dbt_test
