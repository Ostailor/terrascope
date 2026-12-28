# Build from the repository root: docker build -f backend/Dockerfile .
FROM python:3.13-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/opt/venv/bin:$PATH"
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin terrascope
WORKDIR /srv/terrascope

FROM base AS uv
RUN /usr/local/bin/python -m pip install --no-cache-dir --disable-pip-version-check uv==0.6.16
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never

FROM uv AS deps
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

FROM base AS assets
COPY data/processed/ ./data/processed/
COPY data/provenance/ ./data/provenance/
RUN chmod -R a+rX data/

FROM base AS snapshot
COPY --from=assets /srv/terrascope/data/ ./data/

# Keep the database import separate from both FastAPI and the training stack.
FROM uv AS loader-deps
RUN uv venv /opt/venv && uv pip install --python /opt/venv/bin/python --no-cache \
    'psycopg[binary]==3.3.11' pyarrow==25.0.1 h3==4.5.1 numpy==2.5.5 faiss-cpu==1.16.1

FROM snapshot AS loader
COPY --from=loader-deps /opt/venv /opt/venv
COPY pipeline/load_postgis.py ./pipeline/
COPY pipeline/sql/postgis_schema.sql ./pipeline/sql/
USER terrascope
CMD ["python", "pipeline/load_postgis.py"]

FROM snapshot AS api
COPY --from=deps /opt/venv /opt/venv
COPY backend/app/ ./backend/app/
WORKDIR /srv/terrascope/backend
ENV PORT=8000
EXPOSE 8000
USER terrascope
HEALTHCHECK --interval=15s --start-period=40s --timeout=5s --retries=4 \
    CMD ["python", "-c", "import json,os,sys,urllib.request as u; r=u.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/api/health',timeout=4); sys.exit(0 if json.load(r)['ready'] else 1)"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port \"$PORT\""]
