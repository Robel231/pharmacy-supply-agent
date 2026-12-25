# Notes: `up/inventory`

The Inventory page and the per-product demand forecast. For the tech lead to merge into README
("Known limitations") and PROGRESS.

## What is new

- `GET /api/v1/inventory`: one row per active product and branch, riskiest first, with filters
  (`branch_id`, `q`, `abc`, `status`), paging and counts per status.
- `GET /api/v1/inventory/{product_id}/{branch_id}`: batches, open orders and transfers, 60 days
  of sales, 28 days of forecast with its 80% range, weekday profile, events with their learned
  multipliers, and what the latest morning plan decided and why.
- `/inventory` (filters live in the URL) and `/inventory/{product}/{branch}` in the web app.
- Branch staff see only their branch; another branch's product answers 404.

No migration.

## How the numbers stay equal to the plan's

- The morning plan saves the policy and forecast it used for every line in two `sync_state`
  rows (`inventory:lines`, `inventory:forecasts`). The page reads those; it fits nothing itself.
- Stock, orders and transfers are read live, through the functions the planner uses
  (`services/stock.py`, `services/demand_signals.py`, both moved out of `planning.py`).
- With no snapshot, or one older than 7 days, the first reader computes one with the planner's
  own `load_inputs`, behind a per-tenant lock. That took 24 s on my machine, once.
- Integration tests compare the page with `load_inputs` line by line.

## Definitions

- **Below reorder point**: on hand + on order - expected to expire is under the reorder point.
  This is the plan's own test. A line can hold plenty of units and still be below it, when most
  of them will expire first; the page says so on the line.
- **Overstocked**: more than 90 days of demand above the target stock. This threshold is new
  (`core/stock_status.py`) and only colours the page; no decision uses it.
- **Stockout risk**: the chance that demand over the lead time exceeds that same position.

## A change to the plan itself: please review `cea879b`

Nothing adds sales after the seed date, and the planner read the missing days as days with zero
sales, so its forecast sank a little every day. It now treats days on which a branch recorded no
sales at all as unknown. Measured on my database:

| Sales feed | Forecast demand, units a day | Total target stock |
|---|---|---|
| up to date | 584.7 | 10,863 |
| stopped 9 days ago, before the change | 334.9 | 6,828 |
| stopped 9 days ago, after the change | 578.2 | 10,678 |

With an up-to-date feed the output is unchanged. It is one commit, so it can be dropped alone;
the page then still works, but on Sunday its forecasts would be visibly too low.

## Known limits

- Stock does not fall with time in the demo (no sales arrive), so "days of cover" is counted
  from the stock on record. The chart leaves unrecorded days open and says when sales stop.
- Slow movers have large relative errors (over 100% a week for some). The page shows the figure.
- The table has no column sorting: it is paged on the server, and sorting one page would mislead.
- Another branch name in the switcher needs a plan run, as on the other pages.
- `frontend/src/lib/api/expected.ts` is no longer imported by anything, and neither is
  `paths.generated.ts`. Both can be deleted.

## Check on the live demo before the review

1. After deploying, let one morning plan run, or open `/inventory` once and wait. Until then the
   first load computes every forecast, and a proxy with a 30 s limit may cut it off.
2. Open a product and read the chart: the gap since the last recorded sale and the sentence
   under it should both be there.
3. Nothing here calls the model, so nothing needs a model key.
