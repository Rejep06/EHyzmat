ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY infra/maps/map_gateway.py /app/map_gateway.py
COPY infra/geo/tile_server.py /app/tile_server.py
WORKDIR /app
USER 65532:65532
CMD ["python", "/app/map_gateway.py"]
