from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

PROJECT = "/opt/ais/dbt/ais_analytics"

# dbt layers, selected by the tags set per folder in dbt_project.yml, in dependency order.
LAYERS = [
    ("silver", "tag:silver"),
    ("intermediate", "tag:intermediate --exclude tag:detectors"),
    ("detectors", "tag:detectors"),
    ("marts", "tag:marts"),
]


def dbt(task_id: str, command: str) -> BashOperator:
    """Build a task running one dbt command.

    Args:
        task_id: Airflow task id, also used to isolate the dbt artifacts.
        command: dbt sub-command and its selection.

    Returns:
        The BashOperator.
    """
    # One target / log path per task: a layer's tests run alongside the next layer's models
    # and would otherwise overwrite the same manifest and run results.
    return BashOperator(
        task_id=task_id,
        bash_command=(
            f"cd {PROJECT} && dbt {command} --profiles-dir {PROJECT} "
            f"--target ${{DBT_TARGET:-postgres}} "
            f"--target-path target/{task_id} --log-path logs/{task_id}"
        ),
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
    seed = dbt("seed_reference", "seed")
    seed >> dbt("test_reference", "test --select tag:reference")

    # Each layer is built after the previous one; its tests do not block the next layer, so
    # a failing data test never prevents the dashboard tables from being refreshed.
    upstream = seed
    for layer, selector in LAYERS:
        run = dbt(f"run_{layer}", f"run --select {selector}")
        upstream >> run >> dbt(f"test_{layer}", f"test --select {selector}")
        upstream = run
