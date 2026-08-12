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

docker compose --env-file .env.prod "${COMPOSE_FILES[@]}" pull traefik redis
docker compose --env-file .env.prod "${COMPOSE_FILES[@]}" up --build -d
