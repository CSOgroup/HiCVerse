#!/bin/bash
set -e

# db.sqlite3 and log/hgs.log live under BASE_DIR, which is a writable local volume
# (/state). /data is the read-only NAS holding the tile datafiles — never mkdir into
# it: on a read-only CIFS mount that aborts the entrypoint under `set -e`, and the
# directories it wanted are already there anyway.
#
# Django's logging.FileHandler does not create parent directories, so log/ must exist
# before manage.py runs — otherwise the first thing that happens is a crash in
# django.setup() with "Unable to configure handler 'file'".
STATE_DIR="${HIGLASS_SERVER_BASE_DIR:-/data}"
mkdir -p "$STATE_DIR/log"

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
