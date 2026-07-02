#!/bin/bash
set -e

mkdir -p /data/log /data/media

cd /higlass-server

python manage.py migrate --run-syncdb --noinput

exec gunicorn \
  --bind 0.0.0.0:8000 \
  --workers "${WORKERS:-4}" \
  --timeout 300 \
  --log-level warning \
  higlass_server.wsgi:application
