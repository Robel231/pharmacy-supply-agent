# Progress

## Upgrade of 25 December 2026

This section is newer than everything below it. Where they differ, this one is right. Details,
limits and every measurement are in `docs/notes/`: `up-agent.md`, `up-inventory.md`,
`up-transfers.md`.

- **Supplier emails are handled as they arrive** (`process_inbox`, one job per message, applied
  once), with two workers in the deployment. From approving a request for quotes to the
  supplier's reply took 36 to 38 s locally with real Gemini, and from the reply to the
  counter-offer 15 to 21 s.
- **Chat streams** (`POST /api/v1/chat/stream`), renders safe Markdown, and shows each tool call
  as it runs.
- **Telegram** takes invoice photos and voice notes. A spoken question cannot approve anything.
- **Inventory page and product forecast** (`GET /api/v1/inventory`). It reads what the morning
  plan saved.
- **Days without any recorded sales are unknown, not zero.** Before, the forecast sank by a few
  percent for every day the sales feed was behind.
- **One optimiser model** chooses between a purchase, a transfer and both. "Two stages" below is
  history. Transfers went from losing 1,000 to 3,000 ETB in the backtest to breaking even; with
  half the cash and 40 products they still lose about 400 ETB.
- **What-if questions reuse the morning plan's forecasts** when a fingerprint of everything behind
  them (sales, gaps, calendar, weather, settings, the forecasting code) is unchanged: 9 s instead
  of 22 for the calculation, with identical forecasts.
- **Reproducibility.** One worker in reproducible mode repeats a plan exactly. The live plan's
  eight workers stop at the first plan within 0.2% of the best, so two runs can differ inside
  that margin: 3 different plans in 100 runs on two cores, 1 in 200 on twelve. Letting the workers
  take fixed turns removes that but took 19 s instead of 2 on the full catalogue. The test now
  checks both properties; it used to demand identical plans of racing workers and failed under load.
- **Bugs fixed on the way:** most rows of the Expiry page showed another batch's supplier and
  return deadline; a member of staff could receive another branch's order on the web; chat history could
  be read across users of one pharmacy by conversation id; a double approval could run twice;
  branches gave away stock that was still on order; drafts could contain a literal `\n`.
- **A new morning plan withdraws what older plans left undecided and unsent:** quote requests, and
  orders drafted from the price list alone. A plan does not count drafts as stock on its way, so
  approving both would have bought the same goods twice. Orders with a quoted price, re-plans and
  counter-offers stay for the owner. On a copy of the demo's data, 55 waiting proposals became 23.
- **Telegram invoices** name the product behind each difference, and offer the order printed on the
  paper when another one was picked.
- **Live evals on Gemini:** 27 of 27 in each of two runs, including the injection cases.
- **Checks:** ruff, mypy, 548 backend tests, and the frontend's lint, types, tests and build.

## Status at delivery (18 December 2026)

The sections below were written phase by phase and are not rewritten. Where they say "no
frontend yet" or "no frontend pages for these endpoints", read this section instead. There
are no separate Phase 2, 4 or 5 sections; what they delivered is summarised here.

- **Backend:** all phases are built and merged on `dev`: agents, actions and the policy
  engine, order state machine, sourcing with RFQs and counter-offers, LocalMailbox and a Gmail
  provider, job queue and worker, supplier simulator, evals, receiving, recalls, expiry risk
  and the backtest.
- **Web app:** every page in the navigation is wired to `/api/v1` except **Inventory**, which
  shows an empty state because there is no inventory or per-product forecast endpoint. Chat
  answers come back whole, not streamed.
- **Telegram:** briefings, approve/reject/why buttons, `/briefing`, `/pending`, `/plan`, free
  text to the chat agent, and a one-time link command. **Invoice photos and voice notes are
  not built.**
- **Deploy:** a backend image (`backend/Dockerfile`, `backend/deploy/start.sh`) runs the API,
  worker with schedules, simulator and bot in one container; the frontend is on Vercel. No
  Cloud Run config or `render.yaml`; no `docs/demo.md`.
- **Not built:** CSV and Google Sheets onboarding, Amharic, a nightly backtest refresh.
- **Checks:** `make check` green: ruff, mypy, 443 tests.
- **Reading order for a reviewer:** the root `README.md`, then this file.

## Phase 1: foundation, data, forecasting, optimiser (done)

Branch `dev`, not pushed. `make check` is green from a fresh database volume:
`docker compose down -v && docker compose up -d db && make migrate seed check` ran end to end on
18 Dec 2026 (96 tests passed). The GitHub Actions workflow has only been run locally, as its
individual commands, because nothing is pushed.

### How to run

```bash
docker compose up -d db          # Postgres 16 on 127.0.0.1:5544 (dev db `pharmacy`, test db `pharmacy_test`)
make migrate                     # uv sync, create role + databases (waits for the server), alembic upgrade head
make seed                        # python -m app.seed --seed 42: Selam Pharmacy, 180 days ending yesterday (EAT)
make check                       # ruff, ruff format --check, mypy, pytest (unit + Postgres integration)
make plan BUDGET=150000          # python -m app.cli plan --budget 150000 [--date YYYY-MM-DD]
make api                         # uvicorn on :8077, GET /healthz
make reset-db                    # drop every table in the dev database and migrate again
```

Demo users (from the seed, passwords in `.env.example`): `owner@selam.example`,
`bole@`, `piassa@`, `megenagna@selam.example`. No `.env` is needed locally: every setting
defaults to the docker compose database.

### What is built

1. **Skeleton.**
   - `backend/` is a uv project on Python 3.12 with FastAPI. `/healthz` checks the database with a round trip.
   - Tooling: docker compose, a Makefile, `.env.example`, and ruff/mypy/pytest config (mypy is strict on `app/core`).
   - `.github/workflows/ci.yml` runs Postgres 16 as a service on port 5544, then lint, types, migrations and tests, then seeds and prints a plan as a smoke test.
2. **Schema and RLS.** One Alembic migration (`0001`) creates every table in the build plan, all with `tenant_id`:
   - tenants, users, branches, tenant_settings;
   - products, product_aliases, batches, sales (`units` and `demand`), calendar_events, weather_daily;
   - suppliers, supplier_products, supplier_deliveries;
   - purchase_orders, po_lines, po_events, rfqs, rfq_lines, quotes, transfers;
   - recalls, recall_matches, actions, approvals, audit_log, jobs, llm_calls, mailbox.

   Row-level security:
   - Every tenant table has RLS **enabled and forced**. The policy is `tenant_id = current_setting('app.tenant_id')`, set per transaction with `set_config(..., true)` (`app/db.py: tenant_session`).
   - The app connects as `pharmacy_app` (NOSUPERUSER, NOBYPASSRLS). The owner role `pharmacy` is used only by Alembic and `app.dbsetup`.
3. **Deterministic seed** (`python -m app.seed --seed 42`, about 70 s).

   Tenant, people and catalogue:
   - Tenant "Selam Pharmacy" with Bole, Piassa and Megenagna at the coordinates in the plan.
   - An owner and one staff user per branch.
   - 313 product variants of 210 real generics, flagged essential/controlled/weather-sensitive with ETB prices. They include antimalarials, insulin, ORS + zinc, tramadol and diazepam.
   - 6 fictional suppliers with the six personas, at `.example` addresses: cheap but slow and unreliable, reliable but pricey, short-dated stock, partial confirmer, balanced, and prompt-injection emails. Each has its own MOQs, price breaks and minimum order values.

   History (180 days):
   - Demand is generated from a weekday profile, branch size, trends, Ethiopian holidays 2025–2027, the Advent/Abiy Tsom/Filseta fasts, the pollen season and synthetic weather (rain and cold), with negative-binomial noise.
   - A "habit pharmacist" runs the shops day by day: FEFO sales, weekly cash-limited ordering from preferred suppliers, persona-true deliveries (late, short, short-dated).
   - So stockouts (`sales < demand`), overstock, expiring batches and open POs arise from the simulation, not by hand.
   - Scenario hooks add overstock at one branch next to shortage at another, and batches expiring within 30, 60 and 90 days.
4. **`core/forecast.py`.** Damped Holt on the weekday/event-adjusted series:
   - α and β are chosen on a grid, with φ = 0.9.
   - Weekday profile and event multipliers use gamma–Poisson shrinkage toward priors pooled across series (weekday per branch, events across all series).
   - Stockout days are treated as censored.
   - Std comes from rolling-origin one-step errors, as a dispersion ratio. WAPE (daily and weekly) comes from a 28-day holdout.
   - Fallbacks cover new and zero-sales products.
   - 939 series take about 13 s, under the ~20 s requirement.
5. **`core/inventory_policy.py`.**
   - ABC 80/15/5 by revenue and XYZ by the CV of weekly demand.
   - Service level per class comes from tenant settings.
   - `SS = z·sqrt(LT·σd² + d²·σLT²)` with each supplier's measured lead-time mean and std (`core/supplier_stats.py`, shrunk toward the promise).
   - Outputs are the reorder point and the target stock for LT + review period.
6. **`core/optimizer.py`** runs on OR-Tools in two stages (formulation in the module docstring).
   - **Stage 1, transfers:** a MILP (SCIP via pywraplp). The concave value of a stock level, `f(L) = w·m·E[min(D,L)] − H(L)`, is modelled as chord segments with no binaries. Holding is time-in-stock, `H = c·r/365·L²/(2d̄)`. There is a handling cost per unit, a fixed cost per transfer (binary), and a cap of excess above the source's own target (or stock that will expire there).
   - **Stage 2, buying:** CP-SAT over exact-value purchase candidates per line (supplier × price tier × packs).
     - Constraints: at most one candidate per line, budget in santim, and a minimum order value per supplier per branch (binary). MOQ, pack rounding, all-units price breaks and the shelf-life cap are built into the candidates.
     - Costs in the objective: price premium over the cheapest, expiry risk per unit, and supplier risk = P(late) × expected stockout cost + lost sales from a slower lead time.
   - Output per line: quantities, cost, protected sales and margin, and a "why" (position vs target, cover days after, binding constraints, rejected alternatives with landed-cost difference).
   - Also returned: lines left unfunded and why, orders per supplier and branch, and the proven gap.
   - `marginal_value_curve(budgets)` builds the model once and re-solves only the budget row, warm-started from the previous point. It is monotone by construction.
   - **Seed scenario: about 4 s for the plan (optimal within 0.2%), about 16 s for a 9-point curve.**
7. **`core/rebalance.py`** produces transfer candidates (excess above target to lines below target, and expiry rescue). **`core/expiry.py`** gives P(sell before expiry) per batch (FEFO, from the forecast) and ranks actions by value: transfer, return within the window, discount, write-off.
8. **CLI:** `python -m app.cli plan --date YYYY-MM-DD --budget 150000` (`app/services/planning.py` reads everything from Postgres under the tenant's RLS scope).

### Tests: 96, all green (about 40 s)

- **core (81):**
  - forecast (13): weekday and holiday recovery on synthetic data, zero sales, new products, censoring, dispersion, 900-series speed;
  - inventory policy (19): safety-stock maths, ROP and target, ABC 80/15/5, XYZ;
  - optimiser (30): budget, pack rounding, MOQ all-or-nothing and MOQ ≫ demand, min order value (met, not met, unaffordable), price breaks (taken on a fast line, refused on a slow line), shelf-life cap and offer exclusion, transfers preferred when cheaper and capped by source excess, transfer fixed cost, transfer + purchase together, zero and too-small budgets, no offers / zero demand, reliability vs price, essential weight, curve non-decreasing and concave-ish, the "why", reported gap, reproducibility;
  - expiry and rebalance (13), including ranking and return-window edge cases;
  - signals (6).
- **integration against Postgres (8):** the suite resets and migrates `pharmacy_test`, seeds two small tenants, and checks:
  - RLS isolation, writes into another tenant refused, nothing visible without a tenant, the app role has no BYPASSRLS, and every tenant table forces RLS;
  - the planning service end to end (budget, packs, minimum order values, monotone curve);
  - `/healthz` both healthy and degraded.
- **other (7):** seed determinism and scenario coverage (personas, lead times, short-dated rate, stockouts, expiry in 30/60/90 days, overstock next to shortage), and password hashing.

### CLI plan spot-check (seed 42, plan for 2026-12-18, budget 150,000 ETB)

```
Forecasts  939 product-branch series in 12.9 s
           28-day holdout: median daily WAPE 1.26 (A lines 0.95)
           weekly totals: median WAPE 0.51, volume-weighted 0.41
Classes    A 359, B 277, C 303 lines
Budget     150,000 ETB   spend 110,594 ETB (73.7%)   solve 4.1 s (optimal, gap 0.15%)
Protected  46,975 ETB of expected sales (15,285 ETB margin, 808 units) over each line's lead time + review period

Top lines (126 in the plan)
Insulin regular 100 IU/ml 10 ml   Bole       Entoto   1x10  4,821 ETB  protects 2,341
    why: stock 8 vs target 18; covers 19 d; beat Birhan Wholesale Pharma (+18%)
Insulin premixed 70/30 10 ml      Bole       Birhan   1x10  5,590 ETB  protects 2,187
    why: stock 6 vs target 15; covers 21 d; moq; min order value; beat Meridian (+12%)
Diclofenac 50 mg tablet           Bole       Fikir   10x10  1,711 ETB  protects 1,316
    why: stock 30 vs target 127; covers 21 d; min order value; beat Birhan (+6%)
Azithromycin 200 mg/5 ml susp.    Megenagna  Entoto   3x10  3,154 ETB  protects   457
    why: stock 7 vs target 18; covers 44 d; moq; beat Meridian (+25%)

Transfers (88), before buying, e.g.
  Dextromethorphan syrup   Bole -> Piassa       34 units  excess  protects 1,897 ETB
  Amoxicillin 500 mg       Piassa -> Bole       50 units  excess  protects 1,859 ETB
  Cetirizine 10 mg         Megenagna -> Piassa 104 units  excess  protects 1,710 ETB

Orders (9): every one at or above its supplier's minimum, e.g.
  Birhan Wholesale Pharma   Bole   14 lines  15,131 ETB (minimum 15,000)
  Entoto Drug Supplies      Piassa 24 lines  22,520 ETB (minimum  5,000)
  Sheger Medical            Piassa 14 lines   8,036 ETB (minimum  8,000)
Below reorder point but not bought (14): covered_elsewhere 6, not_worth_it 6, shelf_life_cap 2
Expiry risk: 68 batches expected to expire unsold, 55,360 ETB at cost
  (e.g. Ceftriaxone 500 mg, Megenagna, 201 units, P(sell all) 0.00, best action: return 4,653 ETB)

Marginal value curve
      Budget       Spend  Protected sales  Extra per birr
           0           0           23,729                  (transfers only)
      37,500      37,444           39,031            0.41
      75,000      74,951           44,286            0.14
     112,500     110,831           47,172            0.08
     150,000     110,831           47,172            0.00
     300,000     110,612           47,144            0.00
The budget is not binding: the plan needs 110,831 of 150,000 birr.
Timings: inputs 17.9 s (forecast 12.9 s), solve 4.2 s, curve 15.8 s
```

How to read it:
- "Protected sales" is the extra expected sales the plan serves within each line's protection window (lead time + review period). Stock bought for later weeks is cycle stock and is not counted, so it is smaller than the spend.
- The curve is concave. Most value comes from the first 40k birr and from transfers, which cost no cash.
- This week the seed's stock is ample enough that 111k covers every purchase worth making.

### Verified by hand

- **Forecast against the seed's true effects** (median multipliers over 939 series):

  | Effect | True | Recovered |
  |---|---|---|
  | holiday | 0.65 | 0.65 |
  | pre-holiday | 1.25 | 1.37 |
  | fasting | 1.20 | 1.22 |
  | pollen | 1.60 | 1.55 |
  | wet weather (diarrhoeal) | 1.40 | 1.50 |
  | cold-wet weather (respiratory) | 1.45 | 1.50 |

  Forecast versus true demand: median ratio 0.96 (p10 0.82, p90 1.10).
- **Weekly WAPE by sales rate:** 0.92 (< 0.3 units/day), 0.45 (0.3–1), 0.28 (1–3), 0.23 (3–10).
- **Optimiser:** the formulation reached the same optimum as SCIP on the full minimum-order-value model (1.408M vs 1.409M santim objective without transfers; SCIP took 26 s, CP-SAT 3.3 s). Two runs gave identical plans.
- **Plan quality:** read through the plan. It never orders below a supplier's minimum, buys insulin and fast movers first, sends short-dated Entoto stock only where it sells in time, and leaves price breaks alone on slow lines.
- **Fresh volume:** `docker compose up -d db && make migrate seed check` works on a new volume. `dbsetup` waits for initdb.

### Decisions and deviations

- **Two-stage optimiser, CP-SAT for buying.** The build plan allows CP-SAT or MILP. A single model with packs `q ≤ M·y`, MOQ, supplier risk and minimum-order binaries had a weak relaxation. CP-SAT, SCIP and HiGHS all stalled at 15–40% gaps after 15–30 s.
  - Enumerating each line's purchase options with their exact value makes the relaxation tight. CP-SAT then solves the seed scenario in about a second.
  - Transfers have continuous chord segments, so they stay in a MILP and run first. This matches the design's "transfers planned before purchases".
  - Cost: a transfer is made when it is worth it on its own. The joint trade-off "transfer less and buy more" is not explored.
- **Purchase quantities on a grid.** Ranges up to 12 packs are enumerated in full. Longer ones use demand quantiles μ + zσ (z from −1 to 4, every 0.25σ near the mean), the target and the range ends. Candidates that lose more than 5% of their cost are dropped (`filler_loss_max`); the slightly negative ones that remain let an order reach a supplier's minimum.
- **Holding cost is time-in-stock (`∝ L²/d̄`), not a newsvendor salvage loss.** With a flat per-unit holding cost the optimiser bought 250 units of a slow line for a price break, and the objective was flat across very different spends. Leftover stock carries over at cost, so what it really costs is the waiting.
- **Fixed cost per transfer** (tenant setting `transfer_fixed_cost`, 40 ETB) and per-unit handling (0.50 ETB). Without them the plan proposed 280 one- or two-unit moves.
- **CP-SAT uses 8 workers.** With 1–4 workers it does not reach the optimum in time on this model. Results were identical across runs, but multi-worker CP-SAT is reproducible only when it stops on the gap, not on the time limit.
- **Test database:** `pharmacy_test` lives in the same compose container. `app.dbsetup` creates it; there is no second compose service. The build plan says "a `db_test` database"; the name follows the dev database.
- **Holidays, fasting periods and weather are generated in the seed** (`app/seed/calendar_data.py`, synthetic weather). The Nager.Date and Open-Meteo adapters are Phase 2 and will fill the same tables.
- **`stock_snapshots` is not built** (the plan says "if useful"). Positions come from batches (on hand), open PO lines (on order) and `core/expiry.py` (expected to expire).
- **Bulk loading:** COPY is not usable under forced RLS for the app role, so the seed loads with `INSERT … SELECT FROM unnest(arrays)`.
- **Default planning time limit** is 10 s for the plan (it finishes in about 4) and 4 s per curve point.

### Known gaps

- **Login and the job worker under RLS:** RLS hides `users` until a tenant is set, so login by email needs a lookup that runs before the tenant is known, and the worker's cross-tenant `FOR UPDATE SKIP LOCKED` claim needs one too. Both will be a small `SECURITY DEFINER` function in Phases 2 and 4. Nothing uses them yet.
- **Seed load takes about 65 s** for 169k sales rows. EXPLAIN shows the time is in the three foreign-key checks per row (about 78 µs each, the same as a superuser), not in RLS. It is acceptable for a one-off seed; it could drop FKs during the load if it ever matters.
- **Daily WAPE is high for slow movers** (median 1.26 over all series). Most lines sell under one unit a day, so daily counts are mostly 0 or 1. Weekly, volume-weighted WAPE is 0.41, and the forecast is unbiased. The CLI prints both.
- **The 150k budget does not bind on the seed:** the curve is flat above about 111k. It binds below that (0.41 → 0.14 → 0.08 birr protected per birr). A tighter seed or a smaller default budget would make the demo's budget trade-off more visible. This is left for the reviewer to decide.
- **Small non-monotone protected sales:** at budgets where the plan is not budget-bound, protected sales can move by a few birr between curve points. The curve is monotone in the optimiser's objective, not in that derived figure.
- **CI** has not been run on GitHub yet: nothing is pushed. Each step was run locally.
- **No frontend yet** (Phase 4). The API has only `/healthz` (Phase 2 adds `/api/v1`).

## Phase 3: recalls, receiving, expiry, backtest (done, wired; branch `phase3-core`, not pushed)

Built on `phase3-core` (pure logic and adapters first, see `docs/phase3-core-notes.md` for
the module-level details and decisions), then `dev` merged in (no conflicts) and wired.
`make check` green on 19 Dec 2026: ruff, mypy (strict on `app/core`), pytest including the
integration tests on `pharmacy_test`.

### What is wired

| Feature | Service | Endpoints (`/api/v1`) | Actions and policy |
|---|---|---|---|
| Recalls | `services/recalls.py`: openFDA enforcement poll (`adapters/fda.py`), match to catalogue and available batches (`core/recall_match.py`), `Recall` + `RecallMatch` rows | `GET /recalls` (with matched/quarantined counts), `GET /recalls/hits?recall_id=` (affected stock per branch: lot, qty, value, status), `POST /recalls/poll` (owner) | `quarantine` per matched batch: runs at once (hard rule); `return_to_supplier` per supplier: always needs approval. Medium-confidence matches are stored as open matches for review and never block stock. |
| Nightly job | `job_handlers.nightly` now also polls openFDA for the last 14 days | `POST /internal/jobs/nightly` | as above |
| Recall demo | `python -m app.demo.recall_prep [--tenant selam] [--live]` plants pantoprazole 40 mg batches with lot 26030140 (real recall D-0197-2027, FDA report date 2026-12-09), a look-alike "26O30140" and an unaffected lot, then runs the check. Offline by default (recorded openFDA answers). | | |
| Receiving | `services/receiving.py`: photo → `ctx.llm.structured(purpose="receive_invoice", tier="agent", schema=ExtractedInvoice)` (no tools; vision on the agent model) → `core/three_way_match.py` against PO + confirmation | `POST /receiving/{po_id}/extract` (multipart `image`, PNG/JPEG/WebP ≤ 8 MB; books nothing), `POST /receiving/{po_id}/confirm` (form field `extraction`: the checked JSON) | Confirm books one batch per matched invoice line (printed lot and expiry, sold FEFO by the existing queries), records `qty_received`, moves the order to `received`, and drafts a `claim_email` action (always needs approval; sends the claim in the order's thread when approved). FakeLLM answers `receive_invoice` with the ground truth of the demo invoice whose bytes match. |
| Expiry | `services/expiry_risk.py`: `core/expiry.py` on available batches, demand = last 56 days of sales | `GET /expiry/risk?horizon_days=` | Lists transfer / return / discount / write-off options with value and deadlines, and the supplier's return deadline (expiry − return window) and days left. |
| Backtest | `services/backtest.py` over `core/backtest.py` | `GET /backtest?service_level=&weekly_budget=&products=&transfers=` | Prepared forecasts cached per (seed, end date, product count) in memory; results cached per parameter set (`cached: true`). |

### Review fixes

- **Price far below the best recent price needs approval** (`core/policy.py`, rule `price_drop`):
  new tenant setting `price_drop_approval_pct`, default 35 (migration 0003, settings API). The
  order handler now passes `price_drops` (% below the last paid unit price). This catches the
  per-tablet vs per-box unit error and a too-good price planted in a supplier email.
- **`untrusted_block`** escapes the block's opening and closing tags in any case and with any
  whitespace or attributes inside the brackets (`tests/test_prompts.py`).

### Backtest numbers (seed 42, 90 days to 2026-12-17, 40 products × 3 branches)

Deterministic runs (CP-SAT with one worker; with the default eight workers a run that
stops on the time limit varies a little between runs, which is why earlier numbers in
this file differed slightly). "Before" is the agent with the old `core/rebalance.py`,
"after" with the fix of 19 Dec (rescues count the destination's own expiring stock;
balancing transfers only where the destination's avoided lost margin pays the move).

**Default budget (habit weekly cash, 33,772 ETB):**

| | Habit baseline | Agent before | Agent after | Agent, no transfers |
|---|---:|---:|---:|---:|
| Stockout days, A lines / all | 85 / 145 | 28 / 55 | 27 / 51 | 15 / 42 |
| Lost sales (ETB) | 23,793 | 6,190 | 4,265 | 3,680 |
| Fill rate | 96.4% | 98.6% | 99.0% | 99.1% |
| Expired value (ETB) | 2,303 | 2,303 | 2,303 | 2,303 |
| Average inventory (ETB) | 83,797 | 96,105 | 98,254 | 105,354 |
| Transfer lines / cost (ETB) | 0 / 0 | 112 / 4,822 | 69 / 2,934 | 0 / 0 |
| Staff hours (stated assumptions) | 205.5 | 74.9 | 65.7 | 53.6 |
| Net money vs baseline (ETB) | | −1,148 | +1,052 | +3,619 |

**Half the weekly cash (16,886 ETB):**

| | Habit baseline | Agent before | Agent after | Agent, no transfers |
|---|---:|---:|---:|---:|
| Stockout days, A lines / all | 782 / 1,119 | 678 / 1,188 | 654 / 1,105 | 661 / 1,183 |
| Lost sales (ETB) | 207,502 | 132,069 | 135,258 | 131,432 |
| Fill rate | 69.9% | 70.9% | 73.9% | 71.6% |
| Average inventory (ETB) | 62,136 | 54,855 | 56,767 | 57,620 |
| Transfer lines / cost (ETB) | 0 / 0 | 84 / 3,632 | 60 / 2,568 | 0 / 0 |
| Staff hours | 122.2 | 51.7 | 46.2 | 34.6 |
| Net money vs baseline (ETB) | | +17,142 | +16,534 | +20,183 |

Honest reading. The fix removed 40% of the transfer lines and turned the default-budget
money result from −1,148 to +1,052 ETB, with fewer stockouts and lost sales. At half cash it
is mixed: fewer stockout days and a better fill rate, but slightly more lost sales value and
a net 608 ETB lower than before. In both settings the agent **without transfers still
does best on money**: the remaining transfers do not pay for themselves in this window. The
likely reason (not yet fixed): the transfer test compares a move with doing nothing over the
destination's cover period, but the real alternative is the destination's next purchase,
which the same plan would make anyway; transfers run first and displace purchases that cost
nothing extra to receive. Against the habit baseline the agent wins clearly on
availability (lost sales −82%, A-line stockout days −68% at the default budget) and staff
time, and the money total is positive in every configuration after the fix. Expired value
is the same in all arms: the only stock to expire was oxytocin no policy could sell. The
first backtest run lost to the baseline on slow lines; that led to two optimizer fixes
(phantom price premium, minimum lots on slow lines), see `docs/phase3-core-notes.md`. The
baseline was never changed.

Timing: forecasts for a product set take ~3–4 s for 4–8 products and ~23–30 s for 40; a run
takes ~2–3 s for 8 products and ~10–16 s for 40 at the default budget (about 80 s at half
cash, where many emergency re-plans hit their time limit). The endpoint defaults to 12 products.

### Known gaps

- **The backtest runs on the seed generator's history** for the tenant's last sales day
  (seed 42), not on the tenant's database rows. Correct for the demo tenant; a real
  pharmacy needs a DB → `BacktestData` reader (the input type is already source-agnostic).
- *(Changed on 25 December, see the top.)* **Transfers still do not pay for themselves in the
  backtest** (see the numbers above).
  The rescue bug (stock sent into a branch whose own batch was expiring) and the cost test
  for balancing transfers are fixed; what remains is that a transfer is judged against
  doing nothing rather than against the destination's next purchase. Until that is
  modelled, `BacktestParams(transfers=False)` / `?transfers=false` shows the agent without
  them.
- **The return-to-supplier action** marks the recalled batches returned when approved but
  does not email the supplier; the claim email after receiving does send.
- **Receiving confirm** takes the extraction back from the client and re-runs the match;
  there is no stored "receipt draft" row, and only lines with a matched product and a
  printed expiry are booked (others stay for a person). Partial receipts of one order are
  not modelled beyond `qty_received` on its lines (the order moves to `received`).
- **The live Gemini vision path is untested here** (no API key in this work); tests use
  FakeLLM with the generated ground truth.
- **The recall poll** asks openFDA for every report in the window (one query), not per
  ingredient; RxNorm is used only when a client is passed (the nightly job passes none, so
  matching is by name, strength and form plus lot).
- **Interactive backtest speed** beyond the reduced product set was not worked on.
- **No frontend pages** for these endpoints yet (the web-app agent's side).
