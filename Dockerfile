FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    WARDWIRE_CONFIG=/config \
    WARDWIRE_DEFAULTS=/app/config \
    WARDWIRE_DATA=/data \
    WARDWIRE_WEB=/app/web

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY web ./web
COPY config ./config

# Unprivilegierter Benutzer; /data gehört ihm (ein neues Volume erbt die Rechte beim ersten Start)
RUN useradd --system --uid 10001 --home /app wardwire && mkdir -p /data /config && chown -R wardwire /data
USER wardwire
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).status == 200 else 1)"

# Builder + Webserver in einem Container. Ohne eingebundenen /config gelten die mitgelieferten Standard-Feeds.
CMD ["python", "-m", "wardwire", "all"]
