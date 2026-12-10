FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake util-linux && rm -rf /var/lib/apt/lists/*
COPY . /opt/judge/
RUN chown -R root:root /opt/judge && chmod -R go-rwx /opt/judge && chmod 0700 /opt/judge
USER root
ENV PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONNOUSERSITE=1
ENTRYPOINT ["python3", "/opt/judge/public_server.py"]
