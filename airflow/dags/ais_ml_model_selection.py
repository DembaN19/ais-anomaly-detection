from datetime import datetime

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

# Manual: compares the Isolation Forest, the LSTM and the attention autoencoders of a zone by
# temporal cross-validation on injected anomalies, with seed stability, and says which one to
# train and pin (ml/evaluation.py). The report is stored with the model versions and in MLflow.
CLI = "cd /opt/ais && python -m services.dma_pipeline.src.ais_dma.cli"

with DAG(
    dag_id="ais_ml_model_selection",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    params={"zone": "danish_waters", "folds": 4, "windows_per_day": 200},
    tags=["ais", "ml"],
) as dag:
    BashOperator(
        task_id="evaluate_models",
        bash_command=(
            f"{CLI} evaluate-models --zone {{{{ params.zone }}}} "
            "--folds {{ params.folds }} --windows-per-day {{ params.windows_per_day }}"
        ),
    )
