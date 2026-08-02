#!/usr/bin/env bash
set -euo pipefail

docker compose --env-file .env.prod pull traefik redis
docker compose --env-file .env.prod up --build -d
