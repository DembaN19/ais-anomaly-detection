FROM python:3.11-slim
WORKDIR /opt/ais
# Deps first (slow, stable layer): editing code must not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Code runs via `python -m` from WORKDIR, no package install needed.
COPY config ./config
COPY libs ./libs
COPY services/ingestion ./services/ingestion
# Run as non-root: a compromised process cannot write outside its own dirs.
RUN useradd --system --no-create-home appuser
USER appuser
CMD ["python", "-m", "services.ingestion.src.ais_ingestion.main"]
