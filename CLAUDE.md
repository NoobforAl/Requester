# Requester: notes for AI coding assistants

Django 6.1 job platform: candidates search and apply, employers post jobs and review
applications. Hourly and shift jobs are first-class. Seven languages (fa is the default).
The README explains the product and deployment; this file is what you need to change code
safely. Python 3.12, managed with `uv`; the code lives in `src/`.

## Commands

```bash
uv sync                # install
make dev               # migrate, build translations, serve on 127.0.0.1:8181 (SQLite, no services)
make seed              # demo data (needs DJANGO_DEBUG=true; make dev sets it)
make fix               # THE GATE: ruff, flake8, djlint, bandit, vulture, mypy (+deprecated), pytest, manage.py check, makemigrations --check
make test              # pytest only (make test-mariadb runs it on a real MariaDB, needs Docker)
make i18n-compile      # build .mo files without gettext; make i18n-check validates the catalogs
```

Run `make fix` before every commit. `manage.py` commands need `DJANGO_DEBUG=true` locally
(`cd src && DJANGO_DEBUG=true uv run python manage.py ...`). Deprecation warnings are test
failures on purpose.

## Layout

| Path | What |
|---|---|
| `src/requester/` | settings, URLs, portal base views (`portal.py`), admin setup (`admin.py`, `unfold_admin.py`) |
| `src/employers/` | `Employer`, `JobPosting`, `Skill`; `search.py` (text search rules), `signals.py` |
| `src/candidates/` | `Candidate`, saved jobs, alerts, search log; `public.py` (pages for visitors), `job_cache.py` |
| `src/applications/` | applications, status history, Celery tasks, AI summaries, `fake_data.py`, seed commands |
| `src/observability/` | JSON logging, request IDs, `/metrics`, Sentry |
| `src/templates/`, `src/static/` | server-rendered HTML, one stylesheet (`css/app.css`), no JS framework |
| `src/locale/` | `.po` catalogs for ar, de, en, fa, fr, ru, zh_Hans |
| `docs/` | `search.md`, `observability.md`, `log-schema.md` |

Tests sit next to the code (`tests.py`, `test_*.py`); shared fixtures are in
`src/conftest.py` (`make_employer`, `make_candidate`, `make_posting`, `make_application`).
The site defaults to Persian, so a test that reads English text must send
`Accept-Language: en` (see `candidates/test_public.py`).

## Rules that are easy to break

- **Keep it light.** The app targets a small server. No Elasticsearch, Kibana, Logstash, Grafana,
  Loki or tracing, and no Prometheus container: they were removed on purpose. Optional features are
  settings a user can turn off (`PROMETHEUS_ENABLED`, `SENTRY_DSN`, `OPENROUTER_API_KEY`). AI is
  OpenRouter only (the local Ollama service was removed on purpose).
- **Search lives in the database.** `JobPosting.search_title/search_location/search_text` are derived
  columns rebuilt by `save()`, by signals (skills, skill rename/delete, employer rename) and by
  `refresh_search_columns()`. After any `bulk_create` of postings call `refresh_search_columns`;
  `save(update_fields=...)` skips the rebuild unless a source field is listed. Add a new searchable
  field to `SEARCH_SOURCES` and `build_search_text`. See `docs/search.md`.
- **Job card HTML is cached** per posting and language (`candidates/job_cache.py`) and shared by every
  visitor: no per-user content and no links that depend on who looks. Per-user parts (match score,
  save button) belong in `_posting_card.html`.
- **Public vs candidate pages.** `/`, `/jobs/`, `/jobs/<id>/` are open to everyone and redirect signed-in
  candidates into `/candidates/...`. Never show an employer's contact e-mail on a public page.
- **Query counts are pinned** in `src/tests/perf/test_query_counts.py` (`PINNED`) and must not grow with
  the number of rows. A changed number needs a reason.
- **Translations:** every user-facing string goes through gettext (`{% trans %}`, `_()`); each new string
  needs an entry in all 7 `.po` files, then `make i18n-compile` and `make i18n-check`. `make i18n`
  (extraction) needs Docker; without it, append entries to the `.po` files by hand. The admin is plain
  English on purpose. Never hard-code left/right in CSS: use logical properties (Persian and Arabic are RTL).
- **Migrations:** MariaDB does not support expression unique constraints (`Lower(...)`); they are skipped
  there. Run `makemigrations --check` (part of `make fix`) and edit data migrations by hand when needed.
- **Line endings:** `Makefile`, `Dockerfile` and `*.sh` must stay LF; Python and templates follow
  `.gitattributes`. When editing from Python on Windows, preserve the file's existing endings.
- **Docker images:** pin the newest released version of each tool, never `latest`.
- **Never expose `/metrics` publicly** (token-protected, 404 otherwise) and **never point the load tests
  or the load generator at production.**

## Git

Work on `main` in small commits (`feat:`, `fix:`, `docs:`, `build:` prefixes as in `git log`). Push only
when the maintainer asks. Do not commit `.env`, databases (`*.sqlite3`), `mariadb_data/`, `redis_data/`
or `es_data/`.
