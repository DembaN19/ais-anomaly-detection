from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="ais_quality",
    start_date=datetime(2026, 1, 1),
    schedule="*/5 * * * *",
    catchup=False,
    max_active_runs=1,
    tags=["ais", "quality"],
) as dag:
    freshness = BashOperator(
        task_id="freshness",
        bash_command=(
            "python /opt/ais/scripts/check_freshness.py "
            "--database-url '${DATABASE_URL}' --max-seconds 120"
        ),
    )
