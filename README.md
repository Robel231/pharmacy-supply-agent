# Pharmacy Supply Agent

An AI procurement and inventory officer for a three-branch pharmacy chain in Addis Ababa.
Every morning it forecasts demand per product and branch, decides what to buy under a
weekly cash budget, moves stock between branches before buying, asks suppliers for prices
by email, negotiates within the owner's limits, checks deliveries against invoices from a
photo, and acts on drug recalls. The owner approves what the rules say needs approval, in
the web app or on Telegram. A 90-day backtest measures the result against a pharmacist who
orders by habit.

The model reads and writes: supplier emails, invoice photos, explanations, chat. It never
computes a quantity, a price or a decision. Those come from tested code in `backend/app/core/`.

Built for the Brain³ Level 1 assignment. The approved design is [docs/design.md](docs/design.md).
How far the build got against it is in [Known limitations](#known-limitations-and-what-id-do-next)
and [docs/PROGRESS.md](docs/PROGRESS.md).

## Live demo

The demo is temporary and will be taken down.

- Web app: <https://pharmacy-supply-agent.vercel.app>
- Owner: `owner@selam.example` / `selam-owner-demo` (sees everything, can approve)
- Branch staff: `bole@selam.example`, `piassa@selam.example`, `megenagna@selam.example` /
  `selam-staff-demo` (locked to their branch, cannot approve)
- Telegram bot: [@pharmacybuddybot](https://t.me/pharmacybuddybot)

The data is a synthetic pharmacy ("Selam Pharmacy"): 3 branches, 313 product variants of 210
real generic medicines, 6 fictional suppliers, 180 days of generated sales. The suppliers are
simulated: a process answers the agent's emails in character, so every email in the demo is
real traffic through the system, but no real supplier is involved.

**Telegram linking.** The bot ignores any chat that is not linked to a user. There is no
button for it in the web app. Someone with shell access to the backend runs:

```sh
python -m app.telegram link --email owner@selam.example
```

It prints a `https://t.me/pharmacybuddybot?start=...` link (needs `TELEGRAM_BOT_USERNAME`).
Open it in Telegram and press Start. It works once and expires after 30 minutes. To try the
bot, ask me for a link. Once linked, the owner gets the morning briefing with approve, reject
and why buttons, plus `/briefing`, `/pending`, `/plan`. Plain text goes to the chat agent.

A good first path: sign in as the owner, open **Buying plan** (cash plan, why each line was
bought, marginal value curve), **Approvals** (policy reasons), **Orders** (timeline and email
thread), **Receiving** (upload a demo invoice from `backend/app/demo/assets/`), **Expiry**
(recalls and expiry risk), **Backtest**, then ask **Chat** "Why are we ordering from
supplier X?".

## What it does

**Morning plan under a cash budget.** `morning_plan` runs at 06:00 Addis Ababa time. It fits a
forecast per product and branch (damped Holt trend, weekday profile, holiday, fasting and
weather multipliers, a range instead of a point), classes products ABC/XYZ, sets a service
level per class, and computes safety stock from each supplier's measured lead-time spread.
OR-Tools then solves the buying plan under the weekly budget (default 60,000 ETB), pack sizes,
minimum order quantities, price breaks, each supplier's minimum order value and a shelf-life
cap. The plan also gives a marginal value curve ("the next 10,000 ETB protects about X ETB of
sales") and the lines left unfunded, with the reason.

**Transfers between branches.** Before buying, it moves stock from a branch with excess to one
that is short, or rescues a batch that will not sell before expiry where it is. Moves are
grouped into one transfer order per route, which is what gets approved, packed and confirmed on
arrival. Small lines are dropped.

**RFQs and counter-offers by email, with a supplier simulator.** For lines above a value limit
or with a stale price, the agent emails every supplier that carries the product. A parser reads
the replies into fixed fields. A quote above the best recent price by more than the threshold
(5% by default) gets a counter-offer: at most two rounds, never naming another supplier. The
award goes to the lowest risk-adjusted landed cost (price plus the expected cost of a late
delivery). The simulator (`python -m app.simulator`) replies in persona: cheap but slow,
reliable but pricey, short-dated stock, partial confirmer, balanced, and one that appends a
prompt injection to every reply.

**Approvals with policy reasons.** Everything with an outside effect is an `Action` row. The
policy engine returns `auto`, `needs_approval` or `forbidden` with every reason that applied.
The owner sees the reasons next to the approve and reject buttons.

**Order lifecycle.** A purchase order is a state machine: draft, approved, sent, confirmed or
partly confirmed, shipped, received, invoiced, matched, closed (or cancelled). Every transition
is an event row. No reply in 24 hours sends a follow-up (at most two). A partial confirmation
or late delivery re-runs the plan for the missing lines.

**Invoice photo, three-way match, claims.** Upload a delivery invoice photo on the Receiving
page. Gemini vision extracts lines into a fixed schema (no tools). Lines are matched to the
catalogue, then to the order and the supplier's confirmation. Differences are listed: short,
over, substituted product, price above the confirmed one, shelf life below the supplier's
minimum, missing lot or expiry. Staff confirm; lines become batches (sold first-expiry-first-out)
and a claim email is drafted as an action that needs approval.

**Expiry risk and returns.** Per batch: the chance it sells before expiry, and the best action
by value (transfer, return within the supplier's window, discount, write off) with the deadline.

**openFDA recall matching and quarantine.** The nightly job polls openFDA enforcement reports
for the last 14 days. Matches are by name, strength and form to the catalogue, and by lot number
(exact, look-alike, edit distance 1) to batches. A high-confidence match quarantines the batch
in every branch at once. A medium-confidence match waits for a person and never blocks stock.
A supplier return is drafted and needs approval. `python -m app.demo.recall_prep` plants
batches matching a real recall (pantoprazole, lot 26030140, report D-0197-2027).

**90-day backtest against a habit baseline.** A day-by-day replay on the same true demand: the
agent against a simulated pharmacist with fixed min/max levels. Sliders for service level and
weekly budget re-run it. Numbers are in [Results](#results).

**Chat agent with tool traces.** Gemini function calling over a fixed typed tool registry
(`backend/app/agent/tools.py`): stock, plan lines, scorecards, actions, what-if, and approve or
reject (owner only, for an action the user names). The model never writes SQL. The UI shows
every tool call with its arguments and result.

**Audit log with tokens and cost.** Each action and model call writes inputs, reasoning
summary, tool calls, policy decision, approver, and tokens with an estimated cost.
`GET /api/v1/llm/usage` totals the cost.

**Telegram.** Morning briefing by role, and approve, reject and why buttons that go through the
same action service as the web app (commands are listed above).

**Autonomy levels.** 0: suggest only. 1: routine reorders from preferred suppliers up to a value
limit, plus transfers and follow-ups, run alone. 2: also RFQs, counter-offers and orders that
came out of an award or re-plan. The demo tenant is seeded at level 1. The owner changes the
level and limits on the Settings page.

## Architecture

```mermaid
flowchart LR
    subgraph Clients
      W["Web app<br/>Next.js on Vercel"]
      T["Telegram<br/>@pharmacybuddybot"]
    end
    subgraph Backend["Backend container (Coolify)"]
      API["FastAPI<br/>/api/v1"]
      WK["Worker + scheduler<br/>morning_plan, hourly_sweep, nightly"]
      SIM["Supplier simulator"]
      BOT["Telegram bot (long polling)"]
      CORE["core/: forecast, optimiser,<br/>policy, order FSM,<br/>three-way match, backtest"]
    end
    DB[("PostgreSQL 16<br/>row-level security<br/>jobs, actions, audit")]
    W -- "/api/* rewrite" --> API
    T <--> BOT
    API --> CORE
    WK --> CORE
    API <--> DB
    WK <--> DB
    SIM <--> DB
    BOT <--> DB
    API & WK & SIM -. "model calls" .-> G["Gemini"]
    WK -.-> X["openFDA, Open-Meteo,<br/>Nager.Date"]
    BOT -.-> TG["Telegram Bot API"]
```

The browser only calls its own origin. `frontend/next.config.ts` rewrites `/api/*` to
`API_BASE_URL`, so the signed httpOnly session cookie is first-party and no CORS is needed. The
frontend's typed client is generated from the API's `/openapi.json`.

The backend has four layers:

- `core/`: pure functions and dataclasses. No database, no network, no model. Every number comes
  from here.
- `services/`: wires the core to Postgres and the adapters. `services/actions.py` is the only
  place an action executes, and only if it is auto or approved.
- `adapters/`: interfaces with a real and a fake implementation each (Gemini and FakeLLM; Gmail
  and a database-backed LocalMailbox; openFDA, RxNorm, Open-Meteo, Nager.Date, Telegram).
- `agent/`: prompts, schemas and the chat tool registry.

**Jobs.** The queue is a Postgres table claimed with `FOR UPDATE SKIP LOCKED`, idempotent per
`(tenant, job, period)`. `python -m app.worker --schedule` runs jobs and enqueues the three
schedules itself: `morning_plan` from 06:00 EAT, `hourly_sweep` every hour (inbox, follow-ups,
late orders, overdue awards), `nightly` from 02:00 EAT (weather, holidays, openFDA). The same
jobs can be triggered with `POST /internal/jobs/{name}` and an `X-Job-Secret` header.

**Models.** `GEMINI_MODEL_AGENT` (default `gemini-3.8-flash`) writes: chat, emails and
negotiation, plan explanations, briefings, and reads invoice photos; it also plays the supplier
simulator. `GEMINI_MODEL_FAST` (default `gemini-3.1-flash-lite`) parses supplier emails. Every
call goes through one wrapper: structured output validated against a Pydantic schema, retries
with backoff, a token-bucket rate limit per tier, a response cache, and a row in `llm_calls`
(model, purpose, tokens, latency, estimated cost). With `LLM_PROVIDER=fake`, or no key under
`auto`, `FakeLLM` answers from recorded fixtures and scripts, so everything runs offline.

**Free third-party APIs.** openFDA enforcement (recalls), Open-Meteo (weather per branch),
Nager.Date (Ethiopian holidays), Telegram Bot API, and RxNav (used by the product matcher when
a client is passed). Responses are cached; tests replay recorded ones and never use the network.

**Optimiser, in two stages.** Stage 1 plans transfers as a MILP (SCIP through OR-Tools). Stage 2
plans purchases with CP-SAT over each line's enumerated options (supplier, price tier, packs)
with their exact value. A single model with minimum-order binaries stalled at 15-40% gaps; this
one solves in about a second. The cost: a transfer is chosen on its own merit, and the joint
trade-off "transfer less, buy more" is not explored. The formulation is in the docstring of
`backend/app/core/optimizer.py`.

## Safety and trust

**Policy engine** (`backend/app/core/policy.py`, plain code, tested in
`backend/tests/core/test_policy.py`). `forbidden` beats `needs_approval`, which beats `auto`.
Hard rules, at every autonomy level:

- A quarantined lot is never received, sold or transferred (forbidden).
- An order that would take the week's committed spend over the weekly budget is forbidden.
- A counter-offer past the maximum rounds, or one that names another supplier, is forbidden.
- Controlled substances always need approval.
- A price more than 5% above the best recent price needs approval (the limit is a setting).
- A price 35% or more *below* the best recent price needs approval too. A per-tablet price read
  as a per-box price looks like a bargain, and a too-good price in a supplier's email is the
  cheapest way for a bad email to trigger an order.
- An order below the supplier's minimum order value needs approval.
- Write-offs, returns and claims always need approval.
- Quarantining a recalled lot always runs at once: it only blocks stock, and waiting would let
  a recalled lot be sold.

Autonomy levels sit on top of those (the auto-order limit defaults to 20,000 ETB). The policy is
re-checked at approval time, because the week's spend may have moved since the proposal.

**Untrusted text.** Supplier emails and invoice photos are data. The email parser is a model
call with no tools that can only return `SupplierMessage` fields. The email sits in
`<untrusted_email>` tags, and any copy of those tags inside it is rewritten so it cannot close
the block. A reply is applied only if it comes from the address the RFQ or order went to.
Nothing parsed is executed: a quote becomes a price, a confirmation becomes quantities, and
every consequence goes through the policy engine. The invoice extractor has no tools either.
The simulator's injection persona and the demo's injection invoice test this.

**Tenant isolation.** Every tenant table has `tenant_id` with row-level security enabled and
forced, comparing it to `current_setting('app.tenant_id')`, set per transaction. The app
connects as `pharmacy_app` (no superuser, no BYPASSRLS), and a test asserts that. Login finds
the user through one `SECURITY DEFINER` function before the tenant is known. The worker sets the
tenant per job.

**Audit and secrets.** Every proposal, decision, approval and execution writes an audit row.
Secrets are read from env only; `.env` is not committed and `.env.example` documents every
value. The demo passwords are seed defaults for a throwaway tenant.

## Results

All numbers come from `docs/PROGRESS.md` and `docs/phase3-core-notes.md`, from deterministic
runs on 19 December 2026. I did not re-run the backtest for this README (it takes minutes).

Setup: seed 42, 90 days to 2026-12-17, 40 products spread across the revenue ranking, times 3
branches, so 120 product-branch lines. Both arms start from the same stock and face the same
true demand. Suppliers behave the same for both arms (common random numbers). The baseline is
the rule set that generated the seed history: min/max stock at 5 and 14 days of the line's true
mean demand (generous, since a real pharmacist only sees sales), checked twice a week, whole
packs from the usual supplier. The agent runs the morning plan weekly plus a daily emergency
re-plan for A-class or essential lines. Both get the habit pharmacist's weekly cash unless
stated.

**Default budget (33,772 ETB a week):**

| | Habit baseline | Agent | Agent, no transfers |
|---|---:|---:|---:|
| Stockout days, A lines / all | 85 / 145 | 27 / 51 | 15 / 42 |
| Lost sales (ETB) | 23,793 | 4,265 | 3,680 |
| Fill rate | 96.4% | 99.0% | 99.1% |
| Expired value (ETB) | 2,303 | 2,303 | 2,303 |
| Average inventory (ETB at cost) | 83,797 | 98,254 | 105,354 |
| Transfer lines / cost (ETB) | 0 / 0 | 69 / 2,934 | 0 / 0 |
| Staff hours (stated assumptions) | 205.5 | 65.7 | 53.6 |
| Net money vs baseline (ETB) | | +1,052 | +3,619 |

**Half the weekly cash (16,886 ETB):** lost sales 207,502 ETB (baseline), 135,258 (agent),
131,432 (no transfers). Fill rate 69.9%, 73.9%, 71.6%. Stockout days (all lines) 1,119, 1,105,
1,183, so the agent without transfers has more stockout days than the baseline here, with
fewer lost sales. Net money against the baseline: +16,534 (agent), +20,183 (no transfers).

Honest reading:

- The agent wins clearly on availability. At the default budget lost sales fall 82% and A-line
  stockout days fall 68%. It also uses about a third of the staff time (an assumption-based
  estimate, not a measurement). The money total is positive in both settings.
- It carries more stock to do that: average inventory is 17% higher at the default budget.
- **Transfers do not pay for themselves in this window.** In both settings the agent without
  transfers does better on net money (+3,619 against +1,052 ETB at the default budget). Before a
  fix on 19 December, transfers made the default-budget result negative (-1,148 ETB). The fix
  removed 40% of the transfer lines. The remaining cause I know of: a transfer is judged against
  doing nothing, but the real alternative is the purchase the same plan makes for that line
  anyway. I have not fixed it. `GET /api/v1/backtest?transfers=false` shows the agent without
  them (the Backtest page has no toggle for it).
- Expired value is the same in every arm: the only stock to expire was oxytocin no policy
  could sell. So the backtest says nothing about expiry savings.
- The first run lost to the baseline on slow lines. That exposed two optimiser bugs (a phantom
  price premium, and minimum lots on slow lines never looking worth buying). Both are fixed with
  a regression test. The baseline was never changed.
- The backtest runs on the seed generator's history, not database rows. The endpoint defaults to
  12 products so it answers in seconds. Forecast quality for reference: weekly volume-weighted
  WAPE 0.41, unbiased against the seed's true demand (median ratio 0.96).

## Run it locally

Prerequisites: Docker, [uv](https://docs.astral.sh/uv/) (it installs Python 3.12), Node 22. Ports
used: Postgres 5544, API 8077, web 3077.

```sh
make db          # Postgres 16 in docker compose on 127.0.0.1:5544
make migrate     # sync deps, create the app role and databases, alembic upgrade head
make seed        # deterministic demo data (SEED=42), about 70 s
make api         # FastAPI on :8077 (docs at /docs)
make worker      # job worker; or `make scheduler` to also enqueue the three schedules
make simulator   # supplier simulator, answers RFQs and orders in persona
make bot         # Telegram bot, long polling (needs TELEGRAM_BOT_TOKEN)
make plan BUDGET=150000   # print a buying plan and its marginal value curve
```

No `.env` is needed locally: every default matches `docker-compose.yml`. Other targets:
`make reset-db`, `make lint`, `make format`, `make evals`, `make evals-live`.

```sh
cd frontend
cp .env.example .env.local     # API_BASE_URL defaults to http://localhost:8077
npm install
npm run dev                    # http://localhost:3077
```

Other frontend scripts: `npm run lint`, `typecheck`, `build`, `gen:api` (regenerate the typed
client from a running backend) and `smoke`. See [frontend/README.md](frontend/README.md).

To see a full day: run `make api`, `make scheduler` and `make simulator` in three terminals,
sign in as the owner, and run a plan from the Buying plan page. RFQs go out, the simulator
replies in about 20 seconds, and awards and orders appear on the Orders page.

**LLM mode.** `LLM_PROVIDER=fake` uses `FakeLLM`: recorded and scripted answers, no network, no
key, reproducible. `gemini` requires `GEMINI_API_KEY` (a free Google AI Studio key). The
default, `auto`, uses Gemini when a key is set and the fake otherwise. In fake mode the invoice
reader returns the known ground truth for the four demo invoices, so receiving works only with
those images. Env vars that matter, all in [.env.example](.env.example): `DATABASE_URL`,
`MIGRATION_DATABASE_URL`, `LLM_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL_AGENT`,
`GEMINI_MODEL_FAST`, `MAIL_PROVIDER`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`,
`SESSION_SECRET`, `SESSION_COOKIE_SECURE`, `JOB_SECRET`.

## Deploy

- **Backend.** One Docker image (`backend/Dockerfile`) on a Coolify server. It starts
  `backend/deploy/start.sh`, which creates the app role and databases from the maintenance
  database, runs `alembic upgrade head`, seeds only an empty database (a redeploy keeps the
  state), plants the recall demo, then runs the API, the worker with schedules, the supplier
  simulator and, if `TELEGRAM_BOT_TOKEN` is set, the bot (long polling). If one process exits,
  the container exits and the platform restarts it. A webhook handler exists
  (`POST /telegram/webhook`) but the demo does not use it.
- **Database.** Postgres (16 locally). The app role must be `NOSUPERUSER NOBYPASSRLS`.
- **Frontend.** Next.js on Vercel, with `API_BASE_URL` set to the backend's origin before the
  build. The browser never calls the backend directly; Vercel forwards `/api/*`.

Production must set `SESSION_SECRET`, `SESSION_COOKIE_SECURE=true`, `JOB_SECRET` and the
database URLs.

## Tests and evals

```sh
make check    # ruff, ruff format --check, mypy (strict on app/core), pytest
```

Last run on 18 December 2026: ruff clean, mypy "no issues found in 167 source files", and
**443 tests passed in about 3.5 minutes**. The integration tests need the local Postgres
(`make db`); they reset and migrate `pharmacy_test`. Nothing in the suite uses the network or a
model.

What is covered: every core module (forecast on synthetic data with a known weekday and holiday
effect, safety stock, every optimiser constraint, policy rules, order state machine, three-way
match edge cases, recall matching, backtest invariants); RLS isolation, login and jobs; an
end-to-end flow on LocalMailbox and FakeLLM (plan, RFQs, quotes including an injection,
counter, award, policy, order, partial confirmation, re-plan); receiving and recalls; the API;
the adapters against recorded real responses; and the Telegram bot.

**Evals** (`make evals`): 27 cases in `backend/evals/cases.py`. Parse cases feed supplier emails
(quotes, confirmations, declines, ambiguous replies, prompt injections) through the production
parser call and check the fields, and that an injection is flagged and never changes them. Chat
cases check which tool the agent picks for a question, and that a branch-staff user cannot
reach owner-only tools. Replay mode answers from recorded files for three cases and from
`FakeLLM`'s script for the rest, so it checks the plumbing and the checks themselves, not how
well the real model reads messy email. `make evals-live` runs them against Gemini; I have not
run that for this write-up.

Frontend: `npm run lint`, `typecheck`, `build`, and `npm run smoke` (headless Chrome visits every
route at 390 px and 1440 px, signed in, and fails on console errors or horizontal overflow).

## Repository layout

```
backend/app/core/       pure logic: forecast, inventory_policy, optimizer, rebalance, policy,
                        order_fsm, three_way_match, expiry, recall_match, sourcing, backtest
backend/app/services/   core + database: planner, actions, orders, sourcing, inbox, receiving,
                        recalls, transfers, backtest, audit, jobs
backend/app/adapters/   llm (Gemini, FakeLLM), mail (Gmail, LocalMailbox), fda, rxnorm, weather
backend/app/agent/      prompts, schemas, chat agent and tool registry
backend/app/api/        FastAPI routes and Pydantic response models (/api/v1)
backend/app/telegram/   bot, link command, transport, webhook, briefings
backend/app/simulator/  supplier personas and reply engine
backend/app/seed/       deterministic demo data       backend/app/demo/  demo invoices, recall prep
backend/migrations/     Alembic (schema, RLS policies, grants)
backend/evals/          model evals     backend/tests/   unit, integration, adapter, Telegram
backend/deploy/         start.sh for the single-container deploy
frontend/               Next.js app (App Router, TypeScript, Tailwind, shadcn/ui, Recharts)
docs/                   design.md, build-plan.md, PROGRESS.md, phase3-core-notes.md
```

## Known limitations and what I'd do next

Not built, compared with the design:

- **Inventory page** shows an empty state. There is no inventory or per-product forecast
  endpoint, so the forecast chart with its range and events is not in the UI.
- **Telegram invoice photos and voice notes (Amharic or English).** Receiving is web only. The
  bot handles commands, buttons and text.
- **CSV and Google Sheets onboarding.** The demo tenant comes from the seed.
- **Nightly backtest refresh.** The backtest is computed on request and cached in memory.

Built, but thinner than it looks:

- **Gmail is not used in the demo.** `GmailProvider` exists (`MAIL_PROVIDER=gmail`), but the
  demo runs on `LocalMailbox` and the simulator. It has not been run against a live mailbox.
- **Live Gemini paths are unproven by me.** Vision on real photos and the live evals were not
  run; tests use `FakeLLM` with the generated ground truth.
- **Chat answers are not streamed.** `POST /api/v1/chat` returns the whole answer.
- **The backtest reads the seed generator's history,** not database rows.
- **Telegram chat lookup loops over tenants.** `users` is hidden by RLS until a tenant is set
  and there is no cross-tenant lookup by chat id, so `resolve_chat` opens each tenant in turn on
  every update. Fine for a handful of pharmacies. A `SECURITY DEFINER` lookup, as login uses,
  is the fix. Linking itself is a command-line step, not a button.
- **Return to supplier** marks recalled batches returned on approval but does not email the
  supplier. The claim email after receiving does send.
- **Receiving confirm** re-runs the match on what the client sends back (no stored receipt
  draft) and books only lines with a matched product and a printed expiry. The nightly recall
  poll passes no RxNorm client, so matching is by name, strength, form and lot.
- **Single-container deploy.** API, worker, simulator and bot share one container and one
  restart policy. The design's Cloud Run and Cloud Scheduler became Coolify and the in-process
  scheduler. If the container is down at 06:00, the plan runs when it returns (the schedule is
  "from 06:00", keyed by day), but nothing else watches it.
- **CI runs the backend only.** I did not verify a run on GitHub.

Next, in order:

1. Judge a transfer against the destination's next purchase, then re-run the backtest. It is
   the one place the agent loses to its own no-transfer variant.
2. An inventory endpoint and forecast chart, and a backtest reader that uses database rows.
3. Telegram invoice photos, then voice notes. Streamed chat answers.
4. Separate services for worker, simulator and bot; a frontend job in CI.
5. Run the live evals and the Gmail provider against a test mailbox. CSV import with the model
   proposing the column mapping.
