FROM python:3.11-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /uvx /bin/
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --no-dev
COPY src/nestscout ./src/nestscout
RUN uv sync --locked --no-dev
ENTRYPOINT ["/app/.venv/bin/nestscout"]
