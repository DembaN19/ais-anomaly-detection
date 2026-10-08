FROM python:3.11-slim
WORKDIR /opt/ais
COPY pyproject.toml .
COPY libs ./libs
RUN pip install --no-cache-dir .
COPY services/ingestion ./services/ingestion
COPY config ./config
CMD ["python", "-m", "services.ingestion.src.ais_ingestion.main"]
