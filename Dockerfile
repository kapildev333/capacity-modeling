FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements-api.txt .
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements-api.txt
COPY src/capacity/ capacity/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=4s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=2)"]
CMD ["python", "-m", "uvicorn", "capacity.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--limit-concurrency", "64", "--no-proxy-headers", "--no-access-log"]
