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
CMD ["python", "-m", "services.stream_processor.src.ais_processor.consumer"]
