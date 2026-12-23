FROM python:3.12-slim
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NODE_OPTIONS=--max-old-space-size=96
COPY requirements.txt /opt/requirements.txt
RUN pip install --no-cache-dir --only-binary=:all: -r /opt/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends nodejs git jq sqlite3 unzip && rm -rf /var/lib/apt/lists/*
RUN mkdir /workspace && chown 10001:10001 /workspace
COPY run.py /opt/run.py
USER 10001:10001
WORKDIR /workspace
ENV HOME=/workspace
ENTRYPOINT ["python", "-I", "-B", "/opt/run.py"]
COPY web.py /opt/web.py
