# Observability

How Requester produces logs, metrics and error reports. Field-level details of
the logs live in [`log-schema.md`](log-schema.md); the load tests are described
in [`../loadtests/README.md`](../loadtests/README.md).

The project is meant to run on a small server, so it ships no monitoring
containers: no Prometheus, Grafana, Loki, tracing or search stack. The app only
*exposes* Prometheus metrics at `/metrics`; if you run a Prometheus, you point
it there. The endpoint is a setting and can be switched off.

Code: `src/observability/` (logging, request IDs, metrics, Sentry).

## 1. Overview

| Signal | Produced by | Where it goes |
|---|---|---|
| Logs | structlog, one JSON object per line on stdout | `docker logs`, or whatever collects your container logs |
| Metrics | django-prometheus at `/metrics` (token protected, can be disabled) | your own Prometheus, if you run one |
| Errors | sentry-sdk (optional, off without `SENTRY_DSN`) | Sentry (external) |

## 2. Quick start

**Local development: `make dev-all`.** The dev stack (Django dev server,
MariaDB, Redis, Celery, MailHog) plus a Locust load generator that browses the
demo data. Stop it with `make dev-all-down`. `make dev-all-with-load` runs 30
virtual users instead of 5.

**Metrics.** In Docker Compose `/metrics` is on by default but answers 404 until
you set `METRICS_TOKEN` in `.env` (any long random string):

```bash
curl -H "Authorization: Bearer $METRICS_TOKEN" http://localhost:8000/metrics
```

**Turn metrics off** with `PROMETHEUS_ENABLED=false` in `.env`. The route, the
django-prometheus middleware and the database wrapper are then not loaded at all,
so there is no overhead. Outside Docker (`make dev`) the default is off; set
`PROMETHEUS_ENABLED=true` and `METRICS_TOKEN` to try it.

## 3. Configuration

Every variable is optional; the defaults are off or safe.

| Variable | Default | Effect |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Root log level (Django settings and `gunicorn.conf.py`). |
| `LOG_FORMAT` | `console` when `DJANGO_DEBUG` is on, else `json` (gunicorn: `json`) | `json`: one JSON object per line. `console`: `key=value` text for humans. |
| `SERVICE_NAME` | `web` | `service` log field and Sentry tag. Compose sets `web`, `tasks`, `scheduler`. |
| `APP_ENVIRONMENT` | `development` | `environment` log field, Sentry environment fallback. |
| `APP_VERSION` | version from `pyproject.toml` (`0.1.0`) | `version` log field, Sentry release. |
| `LOG_TRUST_FORWARDED_FOR` (setting) | follows `BEHIND_PROXY` | Use the first `X-Forwarded-For` entry as `client_ip`. Only behind a trusted proxy. |
| `PROMETHEUS_ENABLED` | `false` outside Docker; `true` in `docker-compose.yaml` | Adds django-prometheus middleware, DB backend wrapper and the `/metrics` route. `false` removes all of it. |
| `METRICS_TOKEN` | empty | Bearer token for `/metrics`. Empty means `/metrics` returns 404. |
| `METRICS_ALLOWED_IPS` | empty | Optional comma-separated CIDRs that `REMOTE_ADDR` must be in, in addition to the token. |
| `PROMETHEUS_MULTIPROC_DIR` | empty (compose: `/tmp/prometheus-multiproc` on `web`, a tmpfs) | Turns on prometheus_client multiprocess mode. Needed with several gunicorn workers. An empty value is treated as unset. |
| `SENTRY_DSN` | empty | Sentry is off while empty. |
| `SENTRY_TRACES_SAMPLE_RATE` | `0` | Sentry performance monitoring; 0 turns it off. |
| `SENTRY_ENVIRONMENT` | `APP_ENVIRONMENT` | Sentry environment. |
| `DEBUG_TOOLBAR` | `false` | django-debug-toolbar at `/__debug__/` (needs `DJANGO_DEBUG=true` and the dev group). |
| `SILK_ENABLED` | `false` | django-silk at `/silk/`, staff only (needs `DJANGO_DEBUG=true`, the dev group and `migrate`). |
| `LOADGEN_USERS` | `5` | Number of Locust users in the `loadgen` container. |
| `FAKE_DATA_PASSWORD` | empty | Lets the first fake employer and candidate from `seed_fake_data` log in. |

## 4. Logs, metrics and errors

### Logs

**Format.** Every process (gunicorn/runserver `web`, Celery `tasks`, Celery beat
`scheduler`) writes one JSON object per line to stdout. structlog loggers and
plain stdlib loggers (Django, Celery, gunicorn, httpx, ...) go through the same
processor chain. gunicorn's access log is off (`accesslog = None` in
`src/gunicorn.conf.py`) because `RequestLogMiddleware` logs every request as
`http_request`; `gunicorn.error` goes through the same JSON formatter. The field
list and event names are in [`log-schema.md`](log-schema.md).

**Redaction** (applied to every field, recursively):
keys containing `password`, `passwd`, `secret`, `token`, `api_key`,
`authorization`, `cookie`, `sessionid`, `csrftoken`, `card_number`, `cvv` become
`"[REDACTED]"`; e-mail addresses (keys containing `email`, and addresses inside
any string) become `sha256:` plus the first 12 hex characters of the hash; runs
of 13 to 19 digits become `"[REDACTED_CARD]"`. Bodies, headers and cookies are
never logged.

**request_id propagation.**

1. HTTP: `RequestLogMiddleware` keeps an incoming `X-Request-ID` matching
   `^[A-Za-z0-9._-]{1,128}$`, otherwise generates `uuid4().hex`. It sets
   `request.request_id`, binds it to structlog contextvars and returns it in the
   `X-Request-ID` response header. `user_id` is bound in `process_view`.
2. Celery publish: `before_task_publish` copies the current `request_id` into
   the task message header `request_id`.
3. Celery run: `task_prerun` binds `request_id` (from the header, or a new one
   for beat-scheduled tasks), `task_id` and `task_name`; `task_postrun` clears it.

Follow one request across web and Celery with `jq` on the container logs:

```bash
docker compose logs --no-log-prefix web tasks | jq -c 'select(.request_id == "verify-123")'
```

### Metrics

**What is exported.** `web:8000/metrics` (Prometheus job `django`):
django-prometheus request counts and latency histograms by view, method and
status, exceptions by type, DB query counts, errors and durations (DB backend
wrapper for MySQL/SQLite), and the LocMem cache wrapper when no Redis is
configured. There are no MariaDB, Redis or Celery exporters.

**Protection of `/metrics`.** The route exists only with `PROMETHEUS_ENABLED`.
`observability.metrics.metrics_view` answers 404 unless the request sends
`Authorization: Bearer $METRICS_TOKEN` (and, if `METRICS_ALLOWED_IPS` is set,
`REMOTE_ADDR` is inside one of the CIDRs; `X-Forwarded-For` is ignored). Every
refusal is a plain 404 so the endpoint is not discoverable. Never expose it
publicly.

**gunicorn multiprocess mode.** `make deploy` runs gunicorn with several sync
workers (no preload). Each worker has its own registry, so with
`PROMETHEUS_MULTIPROC_DIR` set, prometheus_client writes per-process files there
and `/metrics` aggregates them. `make deploy` empties the directory before
gunicorn starts (compose also mounts it as a tmpfs), and the `child_exit`
hook in `src/gunicorn.conf.py` calls `multiprocess.mark_process_dead(pid)` for a
dead worker. An empty `PROMETHEUS_MULTIPROC_DIR` is removed from the environment
so it does not switch multiprocess mode on by accident.

**Scraping it with your own Prometheus.** Copy this into `prometheus.yml`
(the token goes in a file, so it never shows in the Prometheus UI):

```yaml
scrape_configs:
  - job_name: requester
    metrics_path: /metrics
    authorization:
      type: Bearer
      credentials_file: /etc/prometheus/requester_metrics_token
    static_configs:
      - targets: ["your-server:8000"]
```

If you set `METRICS_ALLOWED_IPS`, include the Prometheus host's address. The
request must reach the app with an allowed `Host` header (`ALLOWED_HOSTS`).

**Example alert rules** (not shipped as a file; there is no Alertmanager here):

```yaml
groups:
  - name: requester
    rules:
      - alert: HighHttp5xxRate  # more than 5% 5xx for 5 minutes
        expr: |
          sum(rate(django_http_responses_total_by_status_view_method_total{status=~"5.."}[5m]))
            / sum(rate(django_http_responses_total_by_status_view_method_total[5m])) > 0.05
        for: 5m
      - alert: HighP95Latency  # p95 above 1 s for 10 minutes
        expr: |
          histogram_quantile(0.95, sum by (le) (rate(django_http_requests_latency_seconds_by_view_method_bucket[5m]))) > 1
        for: 10m
      - alert: TargetDown
        expr: up == 0
        for: 2m
```

Useful queries for the Prometheus UI:

```promql
# Requests per second by status
sum by (status) (rate(django_http_responses_total_by_status_view_method_total[5m]))

# p95 latency per view
histogram_quantile(0.95, sum by (le, view) (rate(django_http_requests_latency_seconds_by_view_method_bucket[5m])))
```

### Errors (Sentry)

Set only `SENTRY_DSN` to turn it on (optional: `SENTRY_ENVIRONMENT`,
`SENTRY_TRACES_SAMPLE_RATE`). The Django and Celery integrations report
unhandled exceptions; ERROR log records become events and INFO records
breadcrumbs; duplicates are dropped by the dedupe integration. The release is
`APP_VERSION`. Events are tagged with `request_id` and `service`.

**PII policy.** No user identity, cookies or request bodies are collected
(`data_collection`), the SDK's sensitive-key denylist masks frame variables,
and `before_send` also strips cookies, auth headers and request bodies. Logs
are redacted as above.

### Bring your own tools

Nothing here stops you from adding more:

* **Prometheus and dashboards:** run Prometheus and Grafana anywhere that can
  reach `/metrics`. The metric names are the standard django-prometheus ones.
* **Logs:** the JSON lines on stdout work with any collector (Vector, Promtail,
  Fluent Bit, a cloud agent). Keep high-cardinality fields (`request_id`,
  `user_id`, `path`) out of index labels.
* **Tracing, search and analytics:** not built in. Earlier versions had
  OpenTelemetry, Jaeger, Elasticsearch, Logstash and Kibana; they were removed
  to keep the project light (see the git history if you want the configs).
* **Database and cache metrics:** run `mysqld_exporter` / `redis_exporter`
  next to your Prometheus and add a scrape job for each.

## 5. Performance

**Query-count tests** (`src/tests/perf/test_query_counts.py`). Each test
renders a page with N=2 objects, grows the data to N=10 and renders it again.
Both counts must be equal (no N+1) and equal to the number in `PINNED`, so a
missing `select_related`/`prefetch_related` fails the test. When a view
legitimately changes its query count, update its entry in `PINNED` (the count
includes the session and user lookups of the auth middleware). They run with
`make test`.

**Benchmarks** (`src/tests/benchmarks/`, pytest-benchmark): log rendering and
redaction, match scores, and the candidate jobs list/search, employer dashboard
and job detail views. `pyproject.toml` adds `--benchmark-disable`, so
`make test` runs them once, untimed.

```bash
make bench         # time them and save the run under .benchmarks/
make bench-check   # compare with the last saved run; fail if any median is 20% slower
```

**CI gate** (`.github/workflows/ci.yml`, job `benchmarks`, pull requests only):
on the same runner it checks out the base commit, saves a baseline
(`--benchmark-save=baseline`, at least 20 rounds, GC off), then checks out HEAD
and runs with `--benchmark-compare=0001 --benchmark-compare-fail=median:20%`.
If the base commit has no benchmarks the gate is skipped. No machine-specific
baseline is committed (`.benchmarks/` is git-ignored).

**Dev profilers** (only with `DJANGO_DEBUG=true` and the dev dependency group;
the Docker production image is built without it):

* `DEBUG_TOOLBAR=true`: django-debug-toolbar on every page (`INTERNAL_IPS`
  127.0.0.1 and ::1).
* `SILK_ENABLED=true`: django-silk at `/silk/` (staff only). Run `migrate`
  after turning it on.

```bash
cd src && DJANGO_DEBUG=true DEBUG_TOOLBAR=true uv run python manage.py runserver
```

## 6. Load testing

Locust scenarios in `loadtests/locustfile.py`: `CandidateUser` (login, list and
search jobs, job detail, save toggle, saved jobs, applications, dashboard),
`EmployerUser` (login, dashboard, jobs, job detail, create and delete a
posting) and `AnonymousUser`. Every request sends `X-Request-ID:
loadtest-<uuid>`, so a run is easy to find in the logs (`grep loadtest-`).

**Never run them against production.** The locustfile refuses any host other
than localhost or a host with a DNS label starting with `staging`, unless `LOADTEST_ALLOW_HOST` is
set to that exact host.

```bash
make loadtest   # headless smoke against the local dev server (needs LOADTEST_* env vars)
```

`make dev-all` runs the same file continuously in the `loadgen` container.
Accounts, staging and distributed runs, and how to read the results:
[`loadtests/README.md`](../loadtests/README.md).

## 7. Troubleshooting

| Symptom | Likely cause | Check / fix |
|---|---|---|
| `/metrics` returns 404 | metrics off, no token, or wrong token | It is 404 on purpose for every refusal. Check `PROMETHEUS_ENABLED=true`, that `METRICS_TOKEN` is set in the container (`docker compose exec web env | grep METRICS`) and that the request sends `Authorization: Bearer <token>`; with `METRICS_ALLOWED_IPS` set, the caller's address must be in it. After changing `.env`, recreate `web`. |
| `/metrics` errors or numbers jump | `PROMETHEUS_MULTIPROC_DIR` missing, not writable, or holding stale files | With several workers it must be set and writable. `make deploy` empties it at start; compose mounts a tmpfs. An empty value is ignored on purpose. |
| `loadgen` never starts | `web` is not healthy yet (first-start seeding) | `docker compose ps`; the healthcheck allows 10 minutes. |
| `make dev-all` logs are plain text | `DJANGO_DEBUG=true` makes `LOG_FORMAT` default to `console` | Set `LOG_FORMAT=json` in `.env` if you want JSON in dev. |
