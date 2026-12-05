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
COPY VERSION CHANGELOG.md ./
# build commit for the footer; declared late so a new commit does not invalidate the pip layer above
ARG GIT_SHA=
ENV WARDWIRE_COMMIT=${GIT_SHA}

# Unprivileged user; /data belongs to it (a new volume inherits the permissions on first start)
RUN useradd --system --uid 10001 --home /app wardwire && mkdir -p /data /config && chown -R wardwire /data
USER wardwire
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=60s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).status == 200 else 1)"

# Builder + web server in one container. Without a mounted /config the bundled default feeds apply.
CMD ["python", "-m", "wardwire", "all"]
