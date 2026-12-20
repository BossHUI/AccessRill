FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 NGX_DB=/data/nginx_analysis.db NGX_DEMO=0 NGX_SETUP=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check \
    && groupadd --gid 10001 nginxlogs && useradd -M -u 10001 -g nginxlogs nginxlogs \
    && mkdir -p /data /config /logs && chown nginxlogs:nginxlogs /data
COPY backend ./backend
COPY frontend ./frontend
COPY test_log1.csv VERSION NOTICE.md LICENSE ./
ARG VERSION
ARG CREATED
ARG REVISION
LABEL org.opencontainers.image.version=$VERSION org.opencontainers.image.created=$CREATED org.opencontainers.image.revision=$REVISION
RUN python -c "from backend.config import VERSION; import sys; assert sys.argv[1] in ('', VERSION)" "$VERSION"
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 CMD ["python","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=3).close()"]
CMD ["python","-m","uvicorn","backend.app:app","--host","0.0.0.0","--port","8000","--workers","1","--no-access-log","--no-proxy-headers"]
