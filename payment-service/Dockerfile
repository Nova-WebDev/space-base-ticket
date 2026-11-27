FROM python:3.14-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml ./
RUN uv sync --no-dev

FROM base AS test

RUN uv sync
COPY . .
CMD ["pytest", "-q", "tests/unit"]

FROM base AS runtime

COPY . .

RUN useradd --system --no-create-home payment \
    && chown -R payment:payment /app
USER payment

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--loop", "uvloop", "--workers", "1", "--timeout-keep-alive", "65", "--timeout-graceful-shutdown", "15"]
