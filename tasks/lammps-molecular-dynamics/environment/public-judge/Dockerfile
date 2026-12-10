FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends build-essential util-linux && rm -rf /var/lib/apt/lists/*
COPY reference-source.tar.gz /tmp/reference-source.tar.gz
RUN mkdir -p /opt/reference/source \
 && tar -xzf /tmp/reference-source.tar.gz --strip-components=1 -C /opt/reference/source \
 && make -C /opt/reference/source/src -j4 serial \
 && cp /opt/reference/source/src/lmp_serial /opt/reference/lmp_serial \
 && rm /tmp/reference-source.tar.gz \
 && chown -R root:65534 /opt/reference \
 && find /opt/reference -type d -exec chmod 0550 {} + \
 && find /opt/reference -type f -exec chmod 0440 {} + \
 && chmod 0550 /opt/reference/lmp_serial
COPY workloads /opt/public/workloads
COPY legacy /opt/public/legacy
RUN chown -R root:root /opt/public \
 && find /opt/public -type d -exec chmod 0555 {} + \
 && find /opt/public -type f -exec chmod 0444 {} +
COPY application_core.py application_judge.py public_server.py /opt/judge/
RUN chown -R root:root /opt/judge && chmod 0700 /opt/judge && chmod 0400 /opt/judge/*
USER root
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "/opt/judge/public_server.py"]
