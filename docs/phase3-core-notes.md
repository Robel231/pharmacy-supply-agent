# Phase 3 core: notes

Pure logic and external adapters for Phase 3, built on `phase3-core` before the
wiring step. Everything here is unit-tested without a database or network.

## What was built

| Module | What it does |
|---|---|
| `app/core/product_match.py` | Fuzzy product text → catalogue: strength/form/pack normalisation, aliases, ingredient canonicalisation, RxNorm-assisted match, confidence high/medium/low. Shared by receiving and recalls. |
| `app/core/three_way_match.py` | Invoice vs PO vs supplier confirmation: short, over, substitute, price above confirmed, shelf life below the promised minimum, missing lot/expiry, duplicates; per-line status, santim impact, claim lines with remedies. |
| `app/core/recall_match.py` | openFDA recall → products and batches: ingredient match (RxNorm ids when present), lot normalisation (exact / look-alike / edit distance 1), expiry windows from `code_info`; quarantine at high confidence, review at medium. |
| `app/adapters/fda.py`, `rxnorm.py` | openFDA enforcement and RxNav clients: httpx, retries with backoff and Retry-After, on-disk cache (dev's `http_cache.CachedJSON`, copied verbatim), typed outputs, fakes. Tests replay recorded real responses (`tests/fixtures/*.json`, recorder `tests/fixtures/record_api.py`). |
| `app/core/receiving_schema.py` | Pydantic schema for invoice-photo extraction (`ExtractedInvoice`) and the prompt constant; amounts converted to santim with Decimal half-up. |
| `app/demo/invoices.py` | Four photographed-looking supplier invoices (Pillow) from seed suppliers and products, with ground-truth JSON beside each PNG: clean, short-dated line, price above confirmed (plus a per-strip billing line), short injection line with a prompt-injection remark. |
| `app/core/backtest.py` | Day-by-day 90-day replay: agent policy vs habit baseline on identical true demand. |
| `app/seed/backtest_input.py` | Seed generator output → `BacktestData` (no DB), with a replay check of the opening stock and a reduced-product selection. |

Dependencies added with `uv add`: `rapidfuzz`, `pillow`.

## Backtest

### The world and the two policies

See the module docstring of `core/backtest.py`. In short: both arms start from the
stock the simulated pharmacy really held on the window's first morning (rebuilt by
replaying the recorded history FEFO: the replay reproduces every recorded sale,
`mismatched_units == 0`), plus orders in transit, and face the same uncensored daily
demand. Suppliers behave identically for both through common random numbers (lead
time, partial fills and shelf life are drawn from seeds keyed by day, supplier,
branch and product, sampled from each supplier's real history).

* **Habit baseline**: the rules that generated the seed history. Min/max of 5/14 days
  of the line's *true* mean demand (generous: a real pharmacist sees only sales),
  checked Mondays and Thursdays, whole packs from the usual supplier, weekly cash.
* **Agent**: the morning plan every Monday exactly as the service runs it (forecast →
  ABC/XYZ service levels → safety stock → expiry risk → transfer candidates → CP-SAT
  buying plan under the remaining weekly budget, MOQs, price breaks, MOVs), plus a
  daily emergency re-plan for A or essential lines below their reorder point.
* Budget: both arms get the habit pharmacist's weekly cash unless overridden.

### Two optimizer defects the backtest found (fixed in `core/optimizer.py`)

The first version of the agent lost to the baseline on C and slow B lines (CY: 59
stockout days vs 4). Tracing one line (an essential, cheap, pack of 100 selling
0.75/day) showed two real bugs, not tuning issues:

1. **Phantom price premium.** The reference unit cost `c_ref` was the cheapest price
   over *all* offers and tiers, including a supplier whose 5-pack MOQ is excluded by
   the shelf-life cap. Every usable offer was then charged a 59 ETB "premium" over a
   price the line can never get. Now `c_ref` uses only tiers whose minimum lot fits
   the shelf-life cap (`_obtainable_unit_prices`).
2. **Minimum lots on slow lines.** The value function credits sales inside the
   protection period but charges holding until the lot sells out, so a lot covering
   four months never looked worth buying until the shelf was empty, and the line
   ran out during the lead time. The holding of the minimum lot is paid whenever it
   is bought; buying now only costs holding it longer. Each option now gets a credit
   `λ = max(0, H(L₀+q) − H(L₀) − c·r/365·q·shift_days)` (zero for lots that sell
   within the period, so fast lines are unchanged). The old `moq_exceeds_need`
   exclusion (MOQ > 3× the period's need) is replaced by the honest test: the
   minimum lot cannot earn back its own holding over its life.
   Also: `covered_elsewhere` was reported whenever a transfer *candidate* existed;
   now only when a transfer was actually chosen.

Regression test: `test_slow_line_with_big_pack_is_bought_before_the_shelf_is_empty`.
The baseline was not changed.

### Numbers (seed 42, window 2026-09-19 → 2026-12-17, 40 products spread over the revenue ranking × 3 branches = 120 lines)

The tables in `docs/PROGRESS.md` (Phase 3) are the current ones: deterministic runs
(one CP-SAT worker) at the default budget (the habit weekly cash, 33,772 ETB) and at half
of it, for the agent before and after the rebalance fix below, and without transfers.
Summary at the default budget:

| Metric | Habit baseline | Agent (after fix) | Agent, no transfers |
|---|---:|---:|---:|
| Stockout days, A lines / all | 85 / 145 | 27 / 51 | 15 / 42 |
| Lost sales (ETB, retail) | 23,793 | 4,265 | 3,680 |
| Fill rate | 96.4% | 99.0% | 99.1% |
| Expired value (ETB) | 2,303 | 2,303 | 2,303 |
| Average inventory (ETB at cost) | 83,797 | 98,254 | 105,354 |
| Transfer lines / cost (ETB) | 0 / 0 | 69 / 2,934 | 0 / 0 |
| Staff hours (stated assumptions) | 205.5 | 65.7 | 53.6 |
| Net money vs baseline (ETB) | | +1,052 | +3,619 |

Before the fix the same deterministic run gave 112 transfer lines costing 4,822 ETB and a
net of −1,148 ETB. At half the cash the agent nets +16,534 ETB after the fix (+17,142
before, +20,183 without transfers); lost sales 207,502 (baseline) → 135,258 ETB.
Expired value is the same in every arm: the only stock to expire in the window was 430
units of oxytocin injection across branches selling 3–4 units each per quarter, which no
policy could sell.

Honest reading: the agent wins clearly on availability and staff time and is positive on
money in every configuration after the fix; it carries more stock to do so, and its
transfers still cost more than they recover (the no-transfer arm is better on money).

### The rebalance fix (19 Dec)

Found by the backtest: `core/rebalance.py` proposed "expiry rescue" transfers from the
branch holding long-dated oxytocin *into* the branch whose own batch was about to expire.
The destination's usable position excluded its own expiring units, so it looked like an
empty shelf; under FEFO it sells its own batch first and the moved units never sell. Now:

* **Rescue room** counts everything the destination holds *and* its own at-risk units
  ahead of the moved batch: room = E[min(D, S + r)] − E[min(D, S)] with S = usable
  position + own at-risk units and D its demand before the moved batch expires.
* **Balancing transfers** need the destination's expected avoided lost margin over its
  cover period, m·(E[min(D, P+u)] − E[min(D, P)]), to exceed fixed + handling·u.
  `BranchStock` now carries `unit_price` and `cover_days`; the candidate's
  [`min_units`, `max_units`] is exactly the range of sizes that pass (the net value is
  concave in u), and stage 1 of the optimiser enforces `min_units · t ≤ x` (new
  `TransferCandidate.min_units`), so it never makes a move below break-even.

Tests: `test_rescue_never_into_a_branch_whose_own_batch_is_expiring` (the oxytocin
shape), `test_rescue_capped_by_what_sells_after_the_destinations_own_stock`,
`test_balancing_transfer_only_when_avoided_margin_beats_its_cost`,
`test_transfer_minimum_size_is_all_or_nothing`.

**Open at the time:** a transfer was judged against doing nothing over the destination's cover
period, while the real alternative is the purchase the same plan makes for that line anyway.
That is the likely reason the remaining transfers did not pay in the backtest. Changed on 25
December 2026: one model weighs both, see `docs/notes/up-transfers.md`. The tables above are from
before that.

### Timing

* Seed generation 4.3 s, conversion 0.6 s.
* `prepare_backtest` (forecasts for 14 plan days, the expensive part, independent of
  the slider parameters): 23 s for 120 lines, 3–4 s for 24 lines (8 products).
* `run_backtest`: 11.6 s for 120 lines (14 weekly CP-SAT plans ≈ 0.55 s each plus
  ~75 small emergency solves); about 2–3 s for 24 lines. Interactive-speed work beyond
  a reduced product set was dropped for the deadline: the service caches prepared
  contexts and results.
* Full catalogue not run for these notes (estimated several minutes).

### Tests

`tests/core/test_backtest.py`: identical demand (units and checksum) in both arms, no
negative stock, weekly budget respected (default and a quarter budget), deterministic
with a seed, metrics add up, agent beats baseline on lost sales / A stockouts / staff
hours on an 8-product seed subset, zero demand, an empty shelf restocked.

## Wiring step

See `docs/PROGRESS.md` (Phase 3 section) once merged.
