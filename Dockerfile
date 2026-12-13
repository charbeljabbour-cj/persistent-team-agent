FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.28 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --extra postgres --no-editable

ENV PATH="/app/.venv/bin:$PATH"
RUN useradd --create-home --uid 10001 agent
USER agent

EXPOSE 8000
ENTRYPOINT ["team-agent"]
CMD ["serve-api", "--host", "0.0.0.0", "--port", "8000"]
