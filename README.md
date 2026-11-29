# Tally

Tally is a time tracking and payroll backend built with FastAPI and PostgreSQL. Employees clock in and out, managers review timesheets, and organizations are kept apart from each other.

Tally is also the home of a **Timesheet Exception Resolution Agent**. When a timesheet needs fixing (a missed clock-out, a wrong shift), the problem becomes an *exception case*. A workflow proposes an adjustment, a manager approves or rejects it, and the approved change is executed. Every step is recorded as an event. The agent itself (LLM analysis, queue triggers, shadow mode) is being built in phases; see [Roadmap](#roadmap).

## Architecture

```
            ┌──────────────────────────── FastAPI app ─────────────────────────────┐
 client ──► │ RequestContextMiddleware ──► routers ──► workflow ──► SQLAlchemy ─────┼──► PostgreSQL
            │ request ID, access log,      auth,       state                       │    (pgvector image)
            │ 500 handler                  users,      machine,                    │
            │                              shifts,     analyzer,                   │
            │                              cases       executor                    │
            └──────────────────────────────────────────────────────────────────────┘
```

- **API layer** (`app/routers`): JWT auth, organization signup, role-based user management (admin, manager, employee), clock-in and clock-out, and the exception cases API.
- **Workflow** (`app/workflow`): an explicit state machine for exception cases. Every change locks the case row (`SELECT ... FOR UPDATE`), checks the transition is allowed, and writes an audit event in the same transaction.

  ```
  received ──► analyzing ──► awaiting_approval ──► approved ──► executed
                   │                  │                │
                   ▼                  ▼                ▼
                 failed            rejected          failed
                   │
                   └──► received   (retry)
  ```

- **Database rules enforce the invariants**, not just Python checks: one open shift per user (partial unique index), lowercase unique emails (unique index and CHECK constraint), and clock-out after clock-in (CHECK constraint).
- **Observability**: JSON logs on stdout. Every line carries the request ID from `X-Request-ID`, or a generated one, which is also returned in the response. Unhandled errors return `{"detail": "Internal server error", "request_id": ...}`, and the full stack trace is logged. SQL parameters and PostgreSQL row details are never logged.

## Quick start with Docker Compose

Requirements: Docker with Compose v2.

```bash
cp .env.example .env
# set JWT_SECRET_KEY in .env to a long random value, for example: openssl rand -hex 32
docker compose up --build -d
curl http://localhost:8000/health
```

The `api` container applies migrations on startup and then serves on port 8000. To use another host port, set `API_PORT`, for example `API_PORT=8001 docker compose up -d`. The interactive API docs are at http://localhost:8000/docs.

Create an organization and its first admin:

```bash
curl -X POST http://localhost:8000/organizations/signup \
  -H "Content-Type: application/json" \
  -d '{"organization_name": "Acme", "admin_name": "Ada", "admin_email": "ada@example.com", "admin_password": "a-long-password"}'
```

## Local development with uv

Requirements: [uv](https://docs.astral.sh/uv/) and Docker (for PostgreSQL).

```bash
cp .env.example .env
uv sync
docker compose up -d db
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

The local app connects to the compose database at `localhost:5432`.

To create a migration after changing `app/models.py`:

```bash
uv run alembic revision --autogenerate -m "describe the change"
```

Review the generated file before applying it.

## Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | yes | none | SQLAlchemy URL, e.g. `postgresql+psycopg://tally:tally@localhost:5432/tally`. Compose overrides the host to `db` inside the `api` container. |
| `JWT_SECRET_KEY` | yes | none | Secret for signing access tokens. Use at least 32 random bytes. |
| `JWT_ALGORITHM` | no | `HS256` | JWT signing algorithm. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | no | `60` | Access token lifetime. |
| `LOG_LEVEL` | no | `INFO` | One of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. Not case-sensitive. |
| `API_PORT` | no | `8000` | Host port compose publishes for the `api` service. Compose only, not read by the app. |

## Running tests

```bash
uv run pytest -v
```

The tests start a throwaway PostgreSQL container with [Testcontainers](https://testcontainers.com/), so Docker must be running. They do not touch your `.env` database. The schema is built by running the real Alembic migrations, and tables are truncated between tests. That means the concurrency tests (simultaneous clock-ins, competing approve and reject) run against real row locks and constraints.

CI runs the same command on every push and pull request to `main` (`.github/workflows/ci.yml`).

## Project structure

```
app/
  main.py               FastAPI app, middleware, router registration, /health
  config.py             settings from environment variables and .env
  database.py           engine, session factory, constraint helpers
  models.py             SQLAlchemy models
  schemas.py            Pydantic request and response models
  security.py           password hashing and JWT helpers
  dependencies.py       current user and role checks
  logging_config.py     JSON log formatter and request ID propagation
  middleware.py         request ID, access log, unhandled error handler
  routers/              auth, organizations, users, shifts, exception_cases
  workflow/             state machine, stub analyzer, stub executor
migrations/             Alembic environment and versions
tests/                  pytest suite (Testcontainers PostgreSQL)
docker/entrypoint.sh    container entrypoint: migrate, then exec uvicorn
Dockerfile              multi-stage uv build, non-root runtime
docker-compose.yml      db (pgvector) and api services
```

## Roadmap

The exception resolution agent is built in eight phases:

1. **Workflow skeleton without LLM**: state machine, audit events, stub analyzer and executor, cases API. *Done.*
2. **Trigger and queue**: email and webhook intake feeding an SQS queue.
3. **Harness and tools**: a self-written agent harness with tool calling, structured output, and guardrails.
4. **Approval and shadow mode**: human approval, plus a shadow mode that compares agent proposals with human decisions.
5. **Multi-tenancy and per-customer config**: per-organization prompts and policies, PostgreSQL row level security.
6. **Mock ticket integration**: executing approved adjustments through a mock ticket API.
7. **Evals and trace**: evaluation suites and a trace page for each case.
8. **Deployment**: running under systemd.
