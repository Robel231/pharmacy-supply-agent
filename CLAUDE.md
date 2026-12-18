# CLAUDE.md

You are the engineer building this project. A reviewer (the tech lead) checks every phase before the next one starts, runs your tests, reads your code and sends back fixes. Build it the way a strong senior engineer would build a product they will demo to a founder who asks "would I pay for this?".

## What we are building

**Pharmacy Supply Agent**: an AI procurement and inventory officer for a small pharmacy chain (three branches in Addis Ababa). The approved design is `docs/design.md`. Read it fully before you start. It is the contract: every feature in it must exist and work, unless `docs/build-plan.md` marks it as droppable.

The phase you are working on, its scope and its acceptance criteria are in `docs/build-plan.md`. Do only your phase, and finish it completely.

Deadline: the whole build ships by 23:59 EAT on Saturday 19 December 2026. Speed matters, but nothing gets shipped half-working.

## Fixed technical decisions (do not change without a note in docs/PROGRESS.md)

- Monorepo: `backend/` (Python), `frontend/` (Next.js), `docker-compose.yml` (local Postgres), `.github/workflows/ci.yml`, `docs/`.
- **Backend:** Python 3.12 via `uv` (`uv python install 3.12`; Python 3.14 is the system Python and OR-Tools may lack wheels for it). FastAPI, Pydantic v2, SQLAlchemy 2.0 (sync, typed `Mapped[...]` models), Alembic, psycopg 3, OR-Tools, numpy, httpx, `google-genai` (Gemini SDK), pytest, ruff, mypy (strict on `app/core`).
- **Database:** Postgres 16. Local through docker compose on port **5544** (5432 is taken on this machine). Production: Neon. Every tenant-owned table has `tenant_id`; Postgres row-level security policies use `current_setting('app.tenant_id')`, set per request/job with `SET LOCAL`.
- **Money** is integer santim (1 ETB = 100 santim) in the DB and in core code. Never floats for money.
- **Deterministic core** in `backend/app/core/`: `forecast.py`, `inventory_policy.py` (ABC/XYZ, service levels, safety stock, reorder points), `optimizer.py` (OR-Tools), `rebalance.py`, `policy.py` (policy engine), `order_fsm.py` (order state machine), `three_way_match.py`, `expiry.py`, `backtest.py`. Pure functions and dataclasses: **no DB, no network, no LLM** in `core/`. Fully unit-tested.
- **Services** in `backend/app/services/` wire the core to the DB and the outside world. **Adapters** in `backend/app/adapters/` behind interfaces, each with a real and a fake implementation:
  - `llm`: `GeminiClient` and `FakeLLM` (replays recorded fixtures). One wrapper for every model call: structured output with a Pydantic schema, retries with backoff, a token-bucket rate limiter, a response cache keyed by prompt hash, and a row in `llm_calls` (model, purpose, tokens in/out, latency, estimated cost, tenant).
  - `mail`: `GmailProvider` (Gmail API, OAuth refresh token from env) and `LocalMailbox` (a DB-backed mailbox, so the whole demo works without Google). Same interface: send, reply in thread, list new messages since a cursor.
  - `telegram`: Bot API over httpx (webhook mode), and a fake for tests.
  - `fda` (openFDA enforcement), `rxnorm` (RxNav), `weather` (Open-Meteo), `holidays` (Nager.Date, country ET): real clients with on-disk/DB caching, plus fixtures for tests. Tests never hit the network.
- **Models:** configurable by env. `GEMINI_MODEL_AGENT` (default `gemini-3.8-flash`) for the planner, chat and negotiation; `GEMINI_MODEL_FAST` (default `gemini-3.1-flash-lite`) for extraction and parsing; vision and audio use the agent model. The model explains and extracts; it **never computes quantities, prices or decisions**. Those come from `core/`.
- **Agents:** Gemini function calling over a fixed, typed tool registry (`backend/app/agent/tools.py`). Every tool call is logged. The model never writes SQL. Supplier emails and invoice photos are untrusted: their parser has **no tools** and returns only schema fields.
- **Actions and policy:** everything with an outside effect (send PO, send RFQ, counter-offer, transfer, quarantine, claim email, write-off) is a typed `Action` row. `core/policy.py` returns `auto | needs_approval | forbidden` with reasons. Only `services/actions.py` executes actions, and only approved or auto ones. Every action writes the audit log (inputs, reasoning summary, tool calls, policy decision, approver, token cost).
- **Jobs:** a Postgres-backed queue (`jobs` table, `FOR UPDATE SKIP LOCKED`), a worker loop (`python -m app.worker`), idempotency keys `(tenant, job_name, period)`, retries with backoff. Scheduled entry points are `POST /internal/jobs/{name}` protected by `X-Job-Secret`. Three schedules: `morning_plan` (daily 06:00 EAT), `hourly_sweep` (inbox + order timeouts), `nightly` (recalls + backtest refresh). In local dev a tiny scheduler loop can call them.
- **API:** FastAPI, versioned under `/api/v1`, Pydantic response models for every endpoint (the frontend client is generated from `/openapi.json`, so the schema must be precise). Auth: email + password, session cookie (signed, httpOnly). Roles: `owner`, `branch_staff`.
- **Frontend:** Next.js (App Router, latest stable), TypeScript strict, Tailwind, shadcn/ui, Recharts, TanStack Query, `openapi-typescript` + `openapi-fetch` generated client (`npm run gen:api`). Responsive: it must work on a phone. A clean, calm, professional look (think Linear/Stripe dashboard), not a template.
- **Time zone:** Africa/Addis_Ababa for every "day". Store UTC.

## Engineering standards (the reviewer checks all of these)

- No fake features. If something is not built, it is not in the UI and `docs/PROGRESS.md` says so. No `TODO: implement` stubs behind working-looking buttons.
- Tests first-class: every core module has unit tests with meaningful assertions (edge cases: zero sales, new product, supplier with no history, budget too small for any MOQ, expired batches, partial deliveries). Services have integration tests against the real Postgres (a test database in docker compose), not mocks of SQL.
- `make check` (or `uv run` equivalents) runs ruff, mypy, pytest. It must be green at the end of every phase. Frontend: `npm run lint`, `npm run typecheck`, `npm run build` green.
- Small, readable modules; type hints everywhere; docstrings on public core functions explaining the maths (forecast, safety stock, optimiser formulation).
- Seeded randomness everywhere (`random.Random(seed)`, `numpy.random.default_rng(seed)`), so the demo and tests are reproducible.
- Secrets only from env (`.env`, never committed; keep `.env.example` complete and documented).
- Commit at every meaningful step with a clear, imperative message ("Add CP-SAT buying plan with budget and MOQ constraints"). Use the repo's configured git identity. **No `Co-Authored-By`, no "Generated with Claude", no AI attribution anywhere** (commits, code, docs). Never push. Work on the `dev` branch.
- At the end of your phase, update `docs/PROGRESS.md`: what is done, how to run it, what you verified by hand, deviations from the design and why, known gaps. Be honest: the reviewer will find gaps you hide, and hidden gaps cost more than admitted ones.

## Running things

- `docker compose up -d db` then `cd backend && uv run alembic upgrade head && uv run python -m app.seed` (deterministic demo data).
- `uv run uvicorn app.main:app --reload --port 8077`, `uv run python -m app.worker`.
- `cd frontend && npm run dev` (port 3077).
- Ports 3000, 5432, 8000 and 8080 are used by other projects on this machine: do not use them and do not stop other containers.
