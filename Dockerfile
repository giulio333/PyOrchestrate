# The official image, ghcr.io/giulio333/pyorchestrate: a project runs in it with two
# lines, `FROM ghcr.io/giulio333/pyorchestrate` and `COPY . .`. How to use it is in
# docs/learn/introduction/docker.mdx.

# The wheel is built in a stage of its own, which does not stay in the image.
FROM python:3.13-slim AS build
WORKDIR /source
COPY . .
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels .

FROM python:3.13-slim

# Ties the package of the registry to this repository.
LABEL org.opencontainers.image.source=https://github.com/giulio333/PyOrchestrate

# The logs are seen at once, and not when a buffer is full.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# Every extra, at the pinned versions. Before the wheel: this layer changes less often.
RUN --mount=type=bind,source=requirements.txt,target=/mnt/requirements.txt \
    pip install --no-cache-dir --require-hashes -r /mnt/requirements.txt
RUN --mount=type=bind,from=build,source=/wheels,target=/mnt/wheels \
    pip install --no-cache-dir --no-deps /mnt/wheels/*.whl

# `docker stop` sends a Ctrl+C. A Python script is the first process of its container,
# and would ignore the default SIGTERM: it would be killed without closing its agents.
STOPSIGNAL SIGINT

# The commands of the orchestrator have no authentication, and stay on 127.0.0.1: the
# CLI and the MCP server are used through `docker exec`.
CMD ["pyorchestrate", "run", "--gateway-host", "0.0.0.0"]
