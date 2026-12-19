FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/relay.db \
    LISTEN_HOST=0.0.0.0 \
    LISTEN_PORT=8080

RUN useradd --system --create-home --uid 10001 relay \
 && mkdir -p /data && chown relay:relay /data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY github_webhook_relay ./github_webhook_relay

USER relay
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD python -c "import urllib.request,os,sys; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('LISTEN_PORT','8080'), timeout=3); sys.exit(0)" || exit 1

CMD ["python", "-m", "github_webhook_relay"]
