# One image for every tier; the role is chosen when the container starts.
# Builds for the Raspberry Pi 5 (arm64) and for x86 PCs/VMs from the same file.
FROM python:3.11-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi>=0.110" "uvicorn>=0.29" "httpx>=0.27" "pydantic>=2.6" \
    "pyyaml>=6.0" "cryptography>=42"
COPY semrescue ./semrescue
COPY data ./data
COPY config ./config
ENV ROLE=edge PORT=8001 CONFIG=config/default.yaml
# Docker marks the container "unhealthy" when /health stops answering (shown in `docker ps`).
HEALTHCHECK --interval=2s --timeout=1s --start-period=5s --retries=2 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health', timeout=1)"
CMD ["sh", "-c", "exec python -m semrescue.tier_service --role $ROLE --port $PORT --host 0.0.0.0 --config $CONFIG --db runtime/$ROLE.db"]
