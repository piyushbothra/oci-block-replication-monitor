FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && useradd --uid 10001 --create-home monitor
COPY replication_monitor.py /app/replication_monitor.py
USER 10001:10001
ENTRYPOINT ["python", "/app/replication_monitor.py"]
