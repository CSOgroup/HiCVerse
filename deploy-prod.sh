#!/usr/bin/env bash
set -euo pipefail

# Production deploy. Both compose files are required.
#
# docker-compose.yml alone is the DEV stack: plain HTTP on one entrypoint, no
# certificates, no secure-headers middleware on any router. docker-compose.prod.yml
# adds TLS, the HTTP->HTTPS redirect and the security headers. Compose silently
# ignores an overlay you forget to pass, so dropping the second -f here does not
# fail — it just quietly serves production over plain HTTP, which browsers holding
# the HSTS pin will refuse outright.

cd "$(dirname "$0")"

COMPOSE_FILES=(-f docker-compose.yml -f docker-compose.prod.yml)

# The monitoring stack deploys with everything else.
#
# It was opt-in previously, which meant it was down after every deploy — the exact
# window in which something is most likely to have broken — and the metrics series
# was full of holes, so "was this worse before or after the change?" had no answer.
#
# The cost is that cadvisor runs `privileged: true` with /, /var/run, /sys,
# /var/lib/docker and /dev/disk mounted, permanently rather than on request. That is
# accepted deliberately: it is the only source of per-container memory, CPU and
# restart counts, which is the OOM signal, and losing that is the one gap the other
# four exporters cannot cover. The other four hold no host access at all.
#
# To deploy without it, drop this flag — the profiled services simply do not start.
MONITORING_PROFILE=(--profile monitoring)

# Certificates must exist as files before the stack comes up. Docker bind mounts
# default to create_host_path, so a missing cert is not an error — Docker creates a
# *directory* at that path, Traefik cannot parse it, and TLS silently degrades to a
# generated self-signed cert. That looks like a certificate problem days later
# instead of a deploy problem now.
for cert in /etc/pki/tls/certs/ca.crt /etc/pki/tls/private/ca.key; do
  if [[ ! -f "$cert" ]]; then
    echo "deploy-prod: missing certificate file: $cert" >&2
    echo "  (paths are set in docker-compose.prod.yml and traefik/dynamic/tls.yml)" >&2
    exit 1
  fi
done

# Third-party images are pulled explicitly so a deploy picks up upstream fixes rather
# than reusing whatever the VM happens to have cached. The monitoring images are named
# here for the same reason; `pull` takes service names, so the profile flag is needed
# for it to resolve the profiled ones at all.
docker compose --env-file .env.prod "${COMPOSE_FILES[@]}" "${MONITORING_PROFILE[@]}" \
  pull traefik redis prometheus grafana cadvisor redis-exporter celery-exporter

docker compose --env-file .env.prod "${COMPOSE_FILES[@]}" "${MONITORING_PROFILE[@]}" \
  up --build -d
