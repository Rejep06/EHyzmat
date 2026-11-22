# Supply scanned, digest-pinned images; no implicit latest tags in production.
ARG UV_IMAGE
ARG PYTHON_IMAGE
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgdal36 libgeos-c1t64 libproj25 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project \
    && groupadd --gid 10001 hyzmat && useradd --uid 10001 --gid 10001 --no-create-home hyzmat
COPY . .
USER 10001:10001
CMD ["uvicorn", "hyzmat.asgi:application", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers", "--ws", "websockets-sansio", "--ws-max-size", "16384", "--timeout-keep-alive", "5", "--timeout-graceful-shutdown", "30"]
