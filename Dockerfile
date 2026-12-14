# One image for the API, the worker and the bot runner; compose.prod.yml picks the command.
# python:3.12-slim is multi-arch, so the same file builds on the Oracle Ampere (ARM) VM.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY adbandit adbandit
COPY bots_runner bots_runner
RUN pip install ".[backend,bots]"

COPY backend backend
COPY ads/catalog.json ads/catalog.json
COPY deploy/start-api.sh deploy/start-api.sh

RUN useradd --create-home --uid 1000 app \
    && mkdir -p backend/staticfiles \
    && chown -R app backend/staticfiles
USER app
WORKDIR /app/backend
