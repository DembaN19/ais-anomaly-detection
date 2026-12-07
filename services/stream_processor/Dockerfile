FROM python:3.11-slim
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
RUN useradd --system --no-create-home appuser \
    && mkdir -p /data/bronze && chown -R appuser /data
USER appuser
CMD ["python", "-m", "services.stream_processor.src.ais_processor.consumer"]
