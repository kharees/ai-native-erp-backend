# AI-Native ERP — Backend

FastAPI async backend for the multi-tenant AI-Native ERP platform.

Split from the monorepo as a standalone repository. Pair with the frontend app, which calls this API at `http://localhost:8000` in development.

## Base URL

| Environment | Base URL |
|---|---|
| Production (Railway) | `https://ai-native-erp-backend-production.up.railway.app` |
| Local | `http://localhost:8000` |

All API routes are mounted under `/api/v1`, so a full request looks like
`https://ai-native-erp-backend-production.up.railway.app/api/v1/auth/login`.
Health probes live at `/health` (shallow) and `/health/detailed` (database).

Interactive docs (`/api/docs`, `/api/redoc`, `/api/openapi.json`) return 404 in
production by design — `main.py` disables them whenever `ENVIRONMENT=production`.
Set `ENABLE_API_DOCS=true` to serve them anyway without downgrading
`ENVIRONMENT` (which would also disable the fail-closed private-bucket check
and enable SQL echo). Note this publishes the full schema publicly.

A frontend pointing at production needs its API base URL set to the Railway URL,
and the deployment's `CORS_ORIGINS` must list that frontend's origin.

## Stack

| Layer | Technology |
|---|---|
| Framework | FastAPI |
| Language | Python 3.12+ |
| ORM | SQLAlchemy 2.0 async |
| Migrations | Alembic |
| Database | PostgreSQL (Supabase or local) |
| Task queue | Celery + Redis |
| AI | OpenAI, Anthropic, Gemini |

## Quick start

### Prerequisites

- Python ≥ 3.12
- PostgreSQL ≥ 16
- Redis ≥ 7 (for Celery)

### Local

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
# source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # fill in secrets and DATABASE_URL

alembic upgrade head
uvicorn main:app --reload   # → http://localhost:8000/api/docs
```

### Docker

```bash
cp .env.example .env   # fill required vars
docker compose up -d postgres redis
docker compose run --rm backend alembic upgrade head
docker compose up
```

## Environment variables

Copy `.env.example` → `.env` and set at least:

| Variable | Description |
|---|---|
| `DATABASE_URL` | asyncpg Postgres URL |
| `SECRET_KEY` | JWT signing key |
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_ANON_KEY` | Supabase anon key |
| `SUPABASE_SERVICE_ROLE_KEY` | Supabase service role (**secret**) |
| `REDIS_URL` | Redis for Celery (default `redis://localhost:6379/0`) |
| `ENABLE_API_DOCS` | Serve `/api/docs` in production (default `false`) |
| `OPENAI_API_KEY` / etc. | AI provider keys |

Never commit `.env`.

## Tests

```bash
python -m pytest -q
```

## Layout

```
app/
  api/          # Route handlers (v1/…)
  core/         # Config, database, security, Celery
  models/       # SQLAlchemy ORM
  schemas/      # Pydantic schemas
  services/     # Business logic & AI
  agent/        # Agent orchestrator / tools
alembic/        # Migrations
tests/          # Pytest suite
main.py         # App entrypoint
```

## Publish to GitHub

```bash
# from this directory
git remote add origin https://github.com/<you>/ai-native-erp-backend.git
git push -u origin main
```
