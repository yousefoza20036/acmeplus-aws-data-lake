# The hosted copy of the dashboard (dashboard/docs/hosting_plan.md). Build context = the REPO ROOT:
#   docker build -f dashboard/Dockerfile -t acmeplus-dashboard .
# Only the files allowed by /.dockerignore are sent (an allow-list): code, queries, semantic.yaml and the two
# files the demo data needs. Never: .git, data, state, saved views, venv, node_modules, cdk.out, powerbi.
#
# Base image from the AWS public mirror of Docker Hub's official image (same image, no Docker Hub pull limits).
# Python 3.14 = the version of the local venv (decision D1).
FROM public.ecr.aws/docker/library/python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_FILE_WATCHER_TYPE=none \
    STREAMLIT_SERVER_RUN_ON_SAVE=false \
    STREAMLIT_CLIENT_TOOLBAR_MODE=viewer \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

# Same pinned versions as dashboard/requirements.txt, without the test tool
COPY dashboard/requirements.txt /tmp/requirements.txt
RUN grep -v '^pytest' /tmp/requirements.txt > /tmp/runtime.txt \
 && pip install -r /tmp/runtime.txt \
 && rm /tmp/requirements.txt /tmp/runtime.txt

# Non-root user; it may write only dashboard/data (the start-up sync and the demo data)
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app

COPY .streamlit/config.toml /app/.streamlit/config.toml
COPY config/dl_dq_checks.json /app/config/dl_dq_checks.json
COPY sql/views/kpi_dictionary.sql /app/sql/views/kpi_dictionary.sql
COPY dashboard/ /app/dashboard/
RUN mkdir -p /app/dashboard/data && chown -R app:app /app/dashboard/data

USER app
EXPOSE 8501
# Hosted (DASHBOARD_HOSTED=1): sync once with a time limit, then Streamlit. Otherwise: Streamlit only.
CMD ["python", "/app/dashboard/hosting/entrypoint.py"]
