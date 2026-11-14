FROM python:3.11-slim
WORKDIR /opt/ais
# Deps first (slow, stable layer): editing code must not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# Code runs from WORKDIR (uvicorn adds it to sys.path), no package install needed.
COPY libs ./libs
COPY config/geo ./config/geo
COPY services/api ./services/api
# Run as non-root: a compromised process cannot write outside its own dirs.
RUN useradd --system --no-create-home appuser
USER appuser
EXPOSE 8000
CMD ["uvicorn", "services.api.src.ais_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
