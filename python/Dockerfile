# KorrectBot — Python build
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DB_PATH=/app/data/korrectbot.db \
    CONFIG_PATH=/app/config.yaml \
    DASHBOARD_HOST=0.0.0.0 \
    DASHBOARD_PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# run as an unprivileged user; /app/data holds the database and feed cache
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin korrectbot \
    && mkdir -p /app/data && chown korrectbot:korrectbot /app/data

COPY --chown=root:root bot ./bot
COPY --chown=root:root config.yaml .

USER korrectbot
VOLUME ["/app/data"]
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=4).status == 200 else 1)" || exit 1

CMD ["python", "-m", "bot.main"]
