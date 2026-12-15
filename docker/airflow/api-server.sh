#!/usr/bin/env bash
# Pins the admin password from .env instead of the random one the simple auth manager
# generates at each container start.
set -euo pipefail

python - <<'PY'
import json
import os

user = os.environ.get("AIRFLOW_ADMIN_USERNAME", "admin")
password = os.environ["AIRFLOW_ADMIN_PASSWORD"]  # required: no default password
path = os.environ["AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"]
with open(path, "w", encoding="utf-8") as handle:
    json.dump({user: password}, handle)
PY

exec airflow api-server --host 0.0.0.0 --port 8080
