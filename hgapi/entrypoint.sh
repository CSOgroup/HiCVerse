#!/bin/bash
set -e

mkdir -p /data/log /data/media

cd /higlass-server

python manage.py migrate --run-syncdb --noinput

# django-prometheus multiprocess: workers write metric files here; reset on start so
# no stale series survive a restart. /tmp is container-local (not the mounted /data).
export PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus_multiproc
rm -rf "$PROMETHEUS_MULTIPROC_DIR"
mkdir -p "$PROMETHEUS_MULTIPROC_DIR"

exec gunicorn \
  --bind 0.0.0.0:8000 \
  --workers "${WORKERS:-4}" \
  --timeout 300 \
  --log-level warning \
  --config /higlass-server/gunicorn_conf.py \
  higlass_server.wsgi:application
