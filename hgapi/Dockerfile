FROM python:3.9-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ make \
    libhdf5-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /higlass-server

COPY requirements-slim.txt .
RUN pip install --no-cache-dir -r requirements-slim.txt

COPY . .

RUN chmod +x /higlass-server/entrypoint.sh

ENV DJANGO_SETTINGS_MODULE=higlass_server.settings
ENV HIGLASS_SERVER_BASE_DIR=/data
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

VOLUME /data
VOLUME /mcool

ENTRYPOINT ["/higlass-server/entrypoint.sh"]
