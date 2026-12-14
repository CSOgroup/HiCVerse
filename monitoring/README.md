# hicVerse monitoring

Prometheus + Grafana + exporters for the hicVerse stack. **Opt-in** — the core stack
runs without it; monitoring only starts when you pass `--profile monitoring`.

## Start

```bash
# set a password first (in .env.dev / .env.prod): GRAFANA_ADMIN_PASSWORD=...
docker compose --env-file .env.dev --profile monitoring up -d --build
```

Bring the core stack up as usual (`docker compose up`) and the monitoring services stay
down. Stop just monitoring with `docker compose --profile monitoring down`.

## Access (SSH tunnel — nothing is public)

Grafana and Prometheus bind to `127.0.0.1` on the host only. Reach them the same way you
reach the dev app on `:8080`:

```bash
ssh -L 3000:localhost:3000 -L 9090:localhost:9090 <dev-host>
```

- Grafana:    http://localhost:3000   (admin / $GRAFANA_ADMIN_PASSWORD)
- Prometheus: http://localhost:9090   (targets at /targets)

There is **no Traefik router** for these — they never appear on the public domain.

## What's collected

| Exporter | Scraped target | Signal |
|---|---|---|
| FastAPI instrumentator | `chromapi:12000/metrics` | per-endpoint rate / errors / latency, 503 shed rate |
| Traefik | `traefik:8082` (internal entrypoint) | edge request rate / status / latency |
| redis_exporter | `redis-exporter:9121` | Redis memory vs maxmemory, clients, evictions |
| celery-exporter | `celery-exporter:9808` | queue depth, task rate / duration / failures |
| cAdvisor | `cadvisor:8080` | **per-container memory / CPU / restarts (the OOM signal)** |

## Dashboards (auto-provisioned, folder "hicVerse")

- **API** — request rate, p50/p95/p99 per endpoint, error + 503 rate.
- **Containers** — memory working set, memory-vs-limit %, CPU, uptime (a drop to ~0 = a
  restart / OOM kill).
- **Jobs & Broker** — Celery queue length + task states, Redis memory vs maxmemory.

Dashboards are committed as JSON (`grafana/dashboards/`) and provisioned read-through, so
edits in the UI are allowed but the files are the source of truth — export and re-commit
to persist changes.

## Alerts

`prometheus/alerts.yml` ships starter rules using the load-test thresholds: API p95 > 15s,
container memory > 80% of its limit, container restart, Redis memory > 80% of maxmemory,
Celery backlog > 20. They evaluate in Prometheus (`:9090/alerts`); wire a notifier
(Alertmanager / Grafana contact point) when you want delivery.

## E-mail alert: API walks over a chromosome

chromAPI's scan watch (`chromapi/core/scan_watch.py`) records, per client, which 1 Mb windows of each
chromosome the data endpoints (`regionSlice`, `compare_groups`, `compartments/*`) have returned. When one
client covers at least half of a chromosome (or 1,000 Mb of the genome) in one session, it sets the
`hv_scan_coverage` gauge and writes a `scan_flagged` line to the access log. Nothing is blocked.
Grafana alerts on the gauge (`grafana/provisioning/alerting/scan-alerts.yml`) and e-mails `ALERT_EMAIL`
through `GF_SMTP_HOST`; set both in the env file. Thresholds: `SCAN_WATCH_*` in `.env.example`.
One flag sends one e-mail: the flag stays visible for 6 h (`SCAN_WATCH_KEEP_S`), shorter than
Grafana's repeat interval, and no message is sent when it clears.
Load tests that shift a window along a chromosome trigger it too.

## Notes

- `/metrics` on chromapi is internal only — Traefik routes `/api`, so it isn't public.
- Celery metrics require `worker_send_task_events` + `task_send_sent_event` (set in
  `chromapi/worker.py`); without them the exporter reports nothing.
- cAdvisor runs privileged with host mounts — expected for container metrics.
