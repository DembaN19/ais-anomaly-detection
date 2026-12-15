# MLflow tracking server + Model Registry, built from PyPI: ghcr.io (the official image) is not
# reachable from every network (DNS blocked behind some VPNs), Docker Hub and PyPI are.
# The [auth] extra brings Flask-WTF, needed by the basic-auth app (CSRF on its forms).
FROM python:3.11-slim
# Security updates of the base image and of the packaging tools it bundles (Trivy gate in CI).
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --upgrade pip setuptools wheel
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    for attempt in 1 2 3 4; do \
      pip install --timeout 120 --retries 10 "mlflow[auth]>=3.9,<4" && break; \
      [ "$attempt" = 4 ] && exit 1; echo "pip attempt $attempt failed, retrying"; sleep 20; \
    done
RUN useradd --system --create-home mlflow && mkdir -p /mlflow && chown mlflow /mlflow
USER mlflow
EXPOSE 5000
