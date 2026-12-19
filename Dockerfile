FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# Playwright's bundled Node runtime needs libatomic before --with-deps can run.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*
COPY mcp_odoo ./mcp_odoo
COPY registry ./registry
ENV MCP_ODOO_RC=/config/config.yaml
ENTRYPOINT ["python", "-m", "mcp_odoo"]
