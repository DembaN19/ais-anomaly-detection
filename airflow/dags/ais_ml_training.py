from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Manual: trains new versions of the Gold ML models of a zone (Isolation Forest, then the
# sequence autoencoder, both on the AIS behaviour; their alerts are crossed with the weather
# when scoring). Training never changes what the daily pipeline scores with: pin a version
# (DMA_IFOREST_VERSION / DMA_SEQUENCE_VERSION) after reading its metrics, then run
# `cli rescore` (docs/runbooks/gold-ml-dma.md).
CLI = "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli"

with DAG(
    dag_id="ais_ml_training",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    params={"zone": "danish_waters", "version": "", "arch": "lstm"},
    tags=["ais", "ml"],
) as dag:
    iforest = BashOperator(
        task_id="train_iforest",
        bash_command=(
            f"{CLI} train-iforest --zone {{{{ params.zone }}}} --version {{{{ params.version }}}}"
        ),
    )
    sequence = BashOperator(
        task_id="train_sequence",
        bash_command=(
            f"{CLI} train-sequence --zone {{{{ params.zone }}}} "
            "--version {{ params.version }} --arch {{ params.arch }}"
        ),
    )
    iforest >> sequence
