# Build once: docker build -t lofi-node-base -f docker/runtime-node.Dockerfile .
FROM node:22-slim
RUN useradd -m -u 10001 appuser
WORKDIR /app
USER appuser
# docker_runner overrides this to the unprivileged lofi service UID so the mounted project
# directory is writable without running project code as root.
ENV NODE_ENV=production
