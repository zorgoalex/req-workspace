FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN pip install --no-cache-dir uv==0.7.16 \
    && uv sync --frozen --extra dev --no-install-project --no-cache

COPY src ./src
RUN uv sync --frozen --extra dev --no-cache

ENV PATH="/app/.venv/bin:${PATH}"

COPY alembic.ini ./
COPY migrations ./migrations
COPY tests ./tests
COPY docker-entrypoint.sh ./docker-entrypoint.sh
RUN chmod +x ./docker-entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["uvicorn", "approval_service.main:app", "--host", "0.0.0.0", "--port", "8000"]
