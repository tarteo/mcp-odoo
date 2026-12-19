FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium
COPY mcp_odoo ./mcp_odoo
COPY registry ./registry
ENV MCP_ODOO_RC=/config/config.yaml
ENTRYPOINT ["python", "-m", "mcp_odoo"]
