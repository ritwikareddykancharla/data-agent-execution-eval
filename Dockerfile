# Unbuilt: Docker is not installed on the machine this was written on.
# Note: MacSandbox needs macOS (sandbox-exec). In a Linux container the API serves the UI and task
# routes, but /v1/execute and /v1/grade need a Linux sandbox backend, which this repository does not
# include (see README, "Not verified").
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --compile-bytecode
COPY bench ./bench
COPY ui ./ui
ENV DX_DATA=/app/data
EXPOSE 8000
CMD ["uv", "run", "--no-dev", "uvicorn", "dataexec.api:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8000"]
