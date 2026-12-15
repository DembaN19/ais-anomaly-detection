FROM python:3.11-slim
# Security updates of the base image and of the packaging tools it bundles (Trivy gate in CI).
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 upgrade -y \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir --upgrade pip setuptools wheel
WORKDIR /opt/ais
# Deps first (slow, stable layer): editing code must not reinstall them. The pip cache mount
# survives rebuilds (even --no-cache) and is shared by the images: a wheel is downloaded once;
# long timeouts and retries for slow networks (the default 15 s timeout fails behind a VPN).
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    pip install --timeout 120 --retries 10 -r requirements.txt
# Code runs via `python -m` from WORKDIR, no package install needed.
COPY config ./config
COPY libs ./libs
COPY storage ./storage
COPY services/ingestion ./services/ingestion
COPY services/stream_processor ./services/stream_processor
# Run as non-root: a compromised process cannot write outside its own dirs.
# /data is the local bronze root (STORAGE_URI default), so it must stay writable.
# pip is not needed at run time (and vendors an old pkg_resources): removed.
RUN pip uninstall -y pip
RUN useradd --system --no-create-home appuser \
    && mkdir -p /data/bronze && chown -R appuser /data
USER appuser
CMD ["python", "-m", "services.stream_processor.src.ais_processor.consumer"]
