FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential cmake libeigen3-dev util-linux \
 && rm -rf /var/lib/apt/lists/*
COPY . /opt/judge/
RUN chown -R root:root /opt/judge \
 && find /opt/judge -type d -exec chmod 0555 {} + \
 && find /opt/judge -type f -exec chmod 0444 {} +
USER root
ENV PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1
ENTRYPOINT ["python3", "/opt/judge/public_server.py"]
