from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

with DAG(
    dag_id="ais_bronze_cold_storage",
    start_date=datetime(2026, 1, 1),
    # Once a day, off-peak: Bronze hours older than 24 h are merged into one Parquet file
    # per hour (zstd level 19) under s3://ais/cold, then deleted from s3://ais/bronze.
    schedule="0 3 * * *",
    catchup=False,
    max_active_runs=1,
    tags=["ais", "storage"],
) as dag:
    BashOperator(
        task_id="archive_bronze_to_cold",
        bash_command=(
            "cd /opt/ais && python -m storage.cold_tier "
            "--backend ${BRONZE_STORAGE_BACKEND:-minio} "
            "--uri ${BRONZE_STORAGE_URI:-s3://ais/bronze} "
            "--hot-hours 24 --codec zstd"
        ),
    )
