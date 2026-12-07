from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Daily enrichment of the Gold ML table with yesterday's DMA archive, through the same code as
# the backfill. It refuses to run if the history has a hole (backfill unfinished or a failed
# day): the failure is the alert. The archive may not be published yet, hence the retries.
with DAG(
    dag_id="ais_dma_daily",
    start_date=datetime(2026, 1, 1),
    schedule="0 6 * * *",
    catchup=False,
    max_active_runs=1,
    # Created paused: unpause after the backfill has completed.
    is_paused_upon_creation=True,
    default_args={"retries": 6, "retry_delay": timedelta(hours=2)},
    tags=["ais", "ml", "dma"],
) as dag:
    daily = BashOperator(
        task_id="daily",
        bash_command="cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli daily",
        execution_timeout=timedelta(hours=6),
    )
    # Per-vessel profile (separate dimensions) and KPIs over the last DMA_RISK_WINDOW_DAYS.
    profile = BashOperator(
        task_id="risk_profile",
        bash_command="cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli risk-profile",
        retries=1,
    )
    daily >> profile
