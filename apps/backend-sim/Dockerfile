FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.18 /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
EXPOSE 8000
# Same image runs the simulator: command ["python", "-m", "simulator.mqtt_runner"]
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
