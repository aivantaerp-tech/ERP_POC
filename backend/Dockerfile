# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.13-slim
# FORWARDED_ALLOW_IPS (read by uvicorn): only these peers may set X-Forwarded-For/-Proto. Never "*" when the
# API port is reachable directly - clients could spoof their IP (API-key allowed_ips, rate limits, audit).
# Set it to the reverse proxy's address/CIDR (e.g. the compose network) in deployment.
ENV PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    ERP_ENV=production ERP_STORAGE_DIR=/var/lib/erp/storage FORWARDED_ALLOW_IPS=127.0.0.1
RUN groupadd --system --gid 10001 erp && useradd --system --uid 10001 --gid erp --home /app --shell /usr/sbin/nologin erp \
    && mkdir -p /var/lib/erp/storage && chown -R erp:erp /var/lib/erp
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY --chown=root:root app ./app
COPY --chown=root:root scripts ./scripts
USER erp
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/healthz')" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
