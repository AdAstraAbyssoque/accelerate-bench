FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake util-linux && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.1.3
WORKDIR /opt/judge
COPY . /opt/judge/
RUN chmod 0555 /opt/judge/server.py /opt/judge/runner.py /opt/judge/healthcheck
USER root
ENV OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
ENTRYPOINT ["python3", "/opt/judge/server.py"]
