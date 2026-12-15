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
# Code runs from WORKDIR (uvicorn adds it to sys.path), no package install needed.
COPY libs ./libs
COPY config/geo ./config/geo
COPY services/api ./services/api
# Run as non-root: a compromised process cannot write outside its own dirs.
# pip is not needed at run time (and vendors an old pkg_resources): removed.
RUN pip uninstall -y pip
RUN useradd --system --no-create-home appuser
USER appuser
EXPOSE 8000
CMD ["uvicorn", "services.api.src.ais_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
