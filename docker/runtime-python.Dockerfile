# Build once: docker build -t lofi-python-base -f docker/runtime-python.Dockerfile .
FROM python:3.11-slim
RUN useradd -m -u 10001 appuser
WORKDIR /app
USER appuser
# docker_runner overrides this to the unprivileged lofi service UID so the mounted project
# directory is writable without running project code as root.
ENV PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
# no CMD/ENTRYPOINT here — the backend supplies the run command per project
