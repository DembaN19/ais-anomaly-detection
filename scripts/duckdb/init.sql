-- Session of `make duckdb-ui`: MinIO through the read-only ais-reader account.
-- The credentials come from the environment (set by scripts/duckdb/ui.sh from .env), never
-- from this file; the endpoint port is substituted by the same script.
CREATE OR REPLACE SECRET minio (
    TYPE s3,
    PROVIDER credential_chain,
    CHAIN 'env',
    ENDPOINT 'localhost:__MINIO_API_PORT__',
    URL_STYLE 'path',
    USE_SSL false,
    REGION 'us-east-1'
);

-- Live AIS feed: `FROM bronze()` (hot hours, many small files, last 24 h) and `FROM cold()`
-- (daily archive). Table macros, not views: a view lists the files when it is created, so an
-- empty prefix or a stopped MinIO would abort the session.
CREATE OR REPLACE MACRO bronze() AS TABLE
    SELECT * FROM read_parquet('s3://ais/bronze/**/*.parquet', hive_partitioning = true, union_by_name = true);
CREATE OR REPLACE MACRO cold() AS TABLE
    SELECT * FROM read_parquet('s3://ais/cold/**/*.parquet', hive_partitioning = true, union_by_name = true);
