from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Manual: processes the whole DMA history (bronze ZIP -> silver -> Gold ML -> Postgres
# aggregates) day by day. Idempotent and resumable: days already complete in the manifest
# are skipped, the run stops at the first failed day, and re-triggering resumes there.
# Unpause ais_dma_daily only once this DAG has finished (docs/runbooks/gold-ml-dma.md).
with DAG(
    dag_id="ais_dma_backfill",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    params={"start": "", "end": ""},  # empty: DMA_START_DATE .. yesterday
    tags=["ais", "ml", "dma"],
) as dag:
    BashOperator(
        task_id="backfill",
        bash_command=(
            "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli backfill "
            "{% if params.start %}--start {{ params.start }}{% endif %} "
            "{% if params.end %}--end {{ params.end }}{% endif %}"
        ),
        retries=0,
    )
