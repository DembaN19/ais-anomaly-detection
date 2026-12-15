#!/usr/bin/env bash
# Opens the DuckDB UI (http://localhost:4213) on the MinIO bucket, read only: the ais-reader
# account may list and read s3://ais, never write nor delete. Run by `make duckdb-ui`.
set -euo pipefail
cd "$(dirname "$0")/../.."

command -v duckdb >/dev/null || { echo "DuckDB introuvable : brew install duckdb" >&2; exit 1; }

env_value() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2-; }
password="$(env_value MINIO_READER_PASSWORD)"
if [ -z "$password" ]; then
  echo "MINIO_READER_PASSWORD absent de .env : python scripts/generate_env_secrets.py" >&2
  echo "puis docker compose up -d minio-init pour créer le compte ais-reader." >&2
  exit 1
fi
port="$(env_value MINIO_API_PORT)"

# Read by the credential_chain secret of init.sql; kept out of the command line (ps).
export AWS_ACCESS_KEY_ID=ais-reader AWS_SECRET_ACCESS_KEY="$password" AWS_REGION=us-east-1
init="$(mktemp)"
trap 'rm -f "$init"' EXIT
sed "s/__MINIO_API_PORT__/${port:-9000}/" scripts/duckdb/init.sql >"$init"
duckdb -init "$init" -ui "$@"
