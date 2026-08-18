FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STOPLIGA_STATUS_HOST=0.0.0.0 \
    STOPLIGA_STATUS_PORT=8080 \
    STOPLIGA_DATA_DIR=/data

WORKDIR /app

COPY app ./app

RUN groupadd --system --gid 10001 status \
    && useradd --system --uid 10001 --gid status --home-dir /home/status status \
    && chown -R status:status /app

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "/app/app/server.py", "--healthcheck"]

CMD ["python", "/app/app/server.py"]
