FROM node:22.23.5-bookworm-slim AS frontend
WORKDIR /build
COPY web/package*.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY twiggy/ ./twiggy/
COPY dataset/ ./dataset/
COPY --from=frontend /build/dist ./web/dist
RUN useradd --system --uid 10001 twiggy
ENV UV_CACHE_DIR=/tmp/twiggy-runtime-uv PYTHONDONTWRITEBYTECODE=1
USER twiggy
EXPOSE 8000
CMD ["sh", "-c", "exec uv run --no-sync uvicorn twiggy.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
