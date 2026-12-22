# NOT used by scripts/install.sh — the default, tested install path runs the backend directly
# on the VPS via systemd + a venv (see scripts/lofi-backend.service), bound to 127.0.0.1 only.
# This Dockerfile is kept only for people who'd rather containerize the backend itself. If you
# use it: publish it on 127.0.0.1 too (`-p 127.0.0.1:8000:8000`), point DOCKER_HOST at the
# docker-socket-proxy from the host (not the raw socket), and do NOT bind-mount
# /var/run/docker.sock into this container — that would recreate exactly the unrestricted
# access problem described in REPORT.md section 1.
FROM python:3.11-slim
WORKDIR /srv
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/ .
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
# 0.0.0.0 here is correct *inside this container* (it's the only way to publish the port out
# of the container at all) — it is not the same thing as the host-level 0.0.0.0 fixed in
# scripts/lofi-backend.service; see the note above.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
