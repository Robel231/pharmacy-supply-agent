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

### Numbers (seed 42, window 2026-09-19 → 2026-12-17, 40 products spread over the revenue ranking × 3 branches = 120 lines, budget = habit weekly cash 33,772 ETB)

| Metric | Habit baseline | Agent | Agent, no transfers |
|---|---:|---:|---:|
| Stockout days, A lines | 85 | 26 | 23 |
| Stockout days, all lines | 145 | 54 | 54 |
| Lost sales (ETB, retail) | 23,793 | 5,705 | 4,990 |
| Lost margin (ETB) | 5,822 | 1,302 | 1,141 |
| Fill rate | 96.4% | 98.7% | 98.8% |
| Expired value (ETB) | 2,303 | 2,303 | 2,303 |
| Average inventory (ETB at cost) | 83,797 | 96,205 | 104,230 |
| Supplier orders / order lines | 216 / 349 | 185 / 414 | 183 / 414 |
| Transfer lines / cost (ETB) | 0 / 0 | 114 / 4,906 | 0 / 0 |
| Staff hours (stated assumptions) | 205.5 | 74.5 | 51.6 |
| Net money vs baseline (ETB) | | −1,151 | +3,422 |

Savings at the default settings: lost sales avoided 18,088 ETB, lost margin avoided
4,520 ETB; inventory is 12,408 ETB *higher* (holding −765 ETB over 90 days);
transfers cost 4,906 ETB; **net money −1,151 ETB**, staff hours saved 131. With
transfers switched off (`BacktestParams(transfers=False)`) service is the same and
**net money is +3,422 ETB**, staff hours saved 154: in this window the transfers do
not pay for themselves (see the rebalance finding below).

At a 99% AX service level: stockout days 55, lost sales 5,385 ETB, inventory 98,910
ETB, net −645 ETB. At half the weekly cash (16,886 ETB): baseline fill 69.9%, agent
70.8%; lost sales 207,502 → 131,594 ETB; **net money +17,224 ETB**, staff hours
122 → 53. The agent spends scarce cash on the lines that earn the most.

Honest reading: the agent wins clearly on availability (stockout days −63%, lost
sales −76%) and staff time; with ample cash it carries ~15% more stock to do so, and
its transfers cost more than they recover in this window. Expired value is the same
in both arms: the only stock to expire in the window was 430 units of oxytocin
injection across branches selling 3–4 units each per quarter, which no policy could
sell.

**Finding for the reviewer (not fixed, outside this phase's modules):**
`core/rebalance.py` proposes "expiry rescue" transfers *from* the branch holding
long-dated stock *into* the branch whose own batch is about to expire (oxytocin,
branch 0 → 1). Under FEFO the destination still cannot sell its expiring batch, so
the move rescues nothing and costs a transfer line. Destination capacity should
subtract the destination's own at-risk units.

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
