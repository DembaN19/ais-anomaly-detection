from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="ais_ml_features",
    start_date=datetime(2026, 1, 1),
    schedule="0 * * * *",
    catchup=False,
    max_active_runs=1,
    tags=["ais", "ml"],
) as dag:
    features = BashOperator(
        task_id="build_features",
        bash_command='python /opt/ais/scripts/build_features.py --database-url "${DATABASE_URL}"',
    )
