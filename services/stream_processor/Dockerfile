FROM python:3.11-slim
WORKDIR /opt/ais
COPY pyproject.toml .
COPY libs ./libs
COPY storage ./storage
RUN pip install --no-cache-dir .
COPY services/ingestion ./services/ingestion
COPY services/stream_processor ./services/stream_processor
COPY config ./config
CMD ["python", "-m", "services.stream_processor.src.ais_processor.consumer"]
