FROM python:3.11-slim
WORKDIR /opt/ais
# Deps first (slow, stable layer): editing code must not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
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
