FROM python:3.12.14-slim
WORKDIR /app/backend
RUN pip install --no-cache-dir uv==0.12.19
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
RUN uv sync --frozen --no-dev && chmod -R a+rX /app/backend && useradd --uid 10001 --create-home flexvpn \
    && mkdir -p /run/flexvpn /var/lib/flexvpn/private \
    && chown flexvpn:flexvpn /run/flexvpn /var/lib/flexvpn/private \
    && chmod 0700 /var/lib/flexvpn/private
USER flexvpn
ENV PATH="/app/backend/.venv/bin:$PATH"
CMD ["uvicorn", "flexvpn.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
