FROM apache/airflow:3.3.2-python3.11
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client curl && rm -rf /var/lib/apt/lists/*
USER airflow
RUN pip install --no-cache-dir "dbt-core==1.12.0" "dbt-postgres==1.11.0" "asyncpg>=0.30,<1" "sqlalchemy>=2,<3" "pyarrow>=18,<22"
COPY --chmod=0755 docker/airflow/api-server.sh /opt/airflow/api-server.sh
