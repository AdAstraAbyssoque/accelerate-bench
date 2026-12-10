FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends util-linux && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir qibo==0.3.0 'quimb[tensor]==1.10.0'
COPY qibotn-reference /opt/qibotn-reference
RUN pip install --no-deps /opt/qibotn-reference
WORKDIR /opt/judge
COPY . /opt/judge/
RUN chmod 0555 /opt/judge && chmod 0444 /opt/judge/*.py && chmod 0555 /opt/judge/healthcheck && mkdir -p /opt/judge/repo/workspace /run/lock && chmod 0755 /tmp /var/tmp /run/lock
USER root
EXPOSE 8080
ENTRYPOINT ["python3", "/opt/judge/server.py"]
