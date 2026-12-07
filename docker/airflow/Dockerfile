FROM apache/airflow:3.3.2-python3.11
USER root
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends postgresql-client curl && rm -rf /var/lib/apt/lists/*
USER airflow
# pip cache mount (kept across rebuilds, even --no-cache) + long timeouts: torch alone is
# ~200 MB, it must never be downloaded twice on a slow link. The whole install is retried:
# dbt-core-experimental-parser downloads a 50 MB binary while building, outside pip's retries,
# and a cut transfer (IncompleteRead) otherwise fails the image.
RUN --mount=type=cache,target=/home/airflow/.cache/pip,uid=50000,gid=0,sharing=locked \
    for attempt in 1 2 3 4; do \
      pip install --timeout 120 --retries 10 \
        "dbt-core==1.12.0" "dbt-postgres==1.11.0" "asyncpg>=0.30,<1" "sqlalchemy>=2,<3" \
        "pyarrow>=18,<22" && break; \
      [ "$attempt" = 4 ] && exit 1; echo "pip attempt $attempt failed, retrying"; sleep 20; \
    done
# Gold ML models (extra "ml" of pyproject.toml); PyTorch from the CPU index, no CUDA.
RUN --mount=type=cache,target=/home/airflow/.cache/pip,uid=50000,gid=0,sharing=locked \
    for attempt in 1 2 3 4; do \
      pip install --timeout 120 --retries 10 \
        --extra-index-url https://download.pytorch.org/whl/cpu \
        "scikit-learn>=1.5,<2" "shap>=0.46,<1" "torch>=2.4,<3" "mlflow-skinny>=3.9,<4" && break; \
      [ "$attempt" = 4 ] && exit 1; echo "pip attempt $attempt failed, retrying"; sleep 20; \
    done
COPY --chmod=0755 docker/airflow/api-server.sh /opt/airflow/api-server.sh
