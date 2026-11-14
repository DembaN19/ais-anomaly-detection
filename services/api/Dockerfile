FROM python:3.11-slim
WORKDIR /opt/ais
COPY pyproject.toml .
COPY libs ./libs
RUN pip install --no-cache-dir .
COPY services/api ./services/api
COPY config/geo ./config/geo
CMD ["uvicorn", "services.api.src.ais_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
