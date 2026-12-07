from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Daily snapshot of the sanctions / vessel lists (UK FCDO, US OFAC SDN, OpenSanctions maritime),
# each stored with its SHA-256, then matching of the whole fleet seen in the DMA history.
# Independent from the AIS DAGs: a list that cannot be downloaded never blocks the Gold ML.
CLI = "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli"

with DAG(
    dag_id="ais_referentials",
    start_date=datetime(2026, 1, 1),
    schedule="0 7 * * *",
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=30)},
    tags=["ais", "ml", "sanctions"],
) as dag:
    refresh = BashOperator(
        task_id="refresh_referentials", bash_command=f"{CLI} refresh-referentials"
    )
    match = BashOperator(task_id="match_sanctions", bash_command=f"{CLI} match-sanctions")
    profile = BashOperator(task_id="risk_profile", bash_command=f"{CLI} risk-profile")
    refresh >> match >> profile
