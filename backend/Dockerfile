FROM python:3.12.16-slim
WORKDIR /app/backend
# PostgreSQL client tools for consistent backups/verification (must match or exceed the server).
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.12.19
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
RUN uv sync --frozen --no-dev && chmod -R a+rX /app/backend && useradd --uid 10001 --create-home flexvpn \
    && mkdir -p /run/flexvpn /var/lib/flexvpn/private /var/lib/flexvpn/backups \
    && chown flexvpn:flexvpn /run/flexvpn /var/lib/flexvpn/private /var/lib/flexvpn/backups \
    && chmod 0700 /var/lib/flexvpn/private /var/lib/flexvpn/backups
USER flexvpn
ENV PATH="/app/backend/.venv/bin:$PATH"
CMD ["uvicorn", "flexvpn.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
