FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app

WORKDIR /app

RUN addgroup --system --gid 1001 app \
    && adduser --system --uid 1001 --ingroup app --home /app app

COPY pyproject.toml README.md LICENSE ./
COPY app ./app
COPY config ./config
COPY scripts ./scripts
COPY evals ./evals

RUN pip install --no-cache-dir . \
    && mkdir -p /app/data \
    && chown -R app:app /app

USER app
EXPOSE 8000

# 启动前若业务库不存在则自动 seed；已存在则跳过。
CMD ["sh", "-c", "python scripts/seed_demo.py --with-runs --if-missing && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]