# Lightweight API image: serves recorded replays and results (no SUMO needed).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY backend/requirements-api.txt /app/backend/requirements-api.txt
RUN pip install --no-cache-dir -r /app/backend/requirements-api.txt

COPY backend/api /app/backend/api
COPY results/replays /app/results/replays
COPY results/web_results.json /app/results/web_results.json

RUN useradd --create-home appuser && chown -R appuser /app
USER appuser

ENV DATA_DIR=/app/results
EXPOSE 8000
CMD ["sh", "-c", "uvicorn backend.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
