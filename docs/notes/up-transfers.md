# Transfers judged against the purchase they replace (branch `up/transfers`)

## Result

Net money of allowing transfers, against the same agent without them, over 90 days. Mean ± standard
error in ETB. The holdout seeds (62 to 73) were run only after the last change to the valuation.

| Holdout seeds | Before | After |
|---|---:|---:|
| 12 products, default budget (12 seeds) | −1,057 ± 240 | +47 ± 271 |
| 12 products, half budget (12 seeds) | −557 ± 283 | +153 ± 202 |
| 40 products, default budget (10 seeds) | −3,336 ± 573 | +21 ± 276 |
| 40 products, half budget (10 seeds) | −2,726 ± 529 | −315 ± 390 |

"Before" is the original transfer arm (commit 85d1f90) against the new no-transfer arm. The
no-transfer arm itself did not measurably move at the default budget: −100 ± 126 (12 products),
+170 ± 72 (40), new minus old, 10 seeds each.

All seeds with the final code:

| | Effect of transfers | Better in |
|---|---:|---:|
| 12 products, default budget | +95 ± 113 | 13 of 40 seeds |
| 12 products, half budget | +137 ± 129 | 14 of 40 |
| 40 products, default budget | −64 ± 106 | 10 of 30 |
| 40 products, half budget | **−406 ± 178** | 9 of 30 |

**Reading.** Transfers no longer cost the agent 1,000 to 3,000 ETB. They now break even at the
default budget; they do not make money in this backtest. Most seeds lose a little (the handling),
a few win a lot. **At half budget with 40 products they still lose about 400 ETB**, some 2% of
what the agent saves there. On seed 42, the demo's seed, transfers still lose slightly.

Seed 42, net against the habit baseline (ETB):

| | Before, with | Before, without | After, with | After, without |
|---|---:|---:|---:|---:|
| 12 products, default | 3,025 | 3,903 | 3,692 | 3,892 |
| 12 products, half | 10,005 | 11,337 | 11,165 | 11,133 |
| 40 products, default | 1,052 | 3,619 | 3,208 | 3,448 |
| 40 products, half | 17,939 | 19,853 | 19,645 | 21,044 |

The two "before" figures at 40 products and half budget depended on the machine's speed (solves
stopped on wall-clock time): PROGRESS recorded 16,534 and 20,183.

## What changed

- `core/optimizer.py`: one CP-SAT model instead of transfers first (SCIP), purchases second. Each
  line picks a purchase, a transfer, or both. The value of a transfer is derived in the module
  docstring, "What a transfer is worth": the write-off avoided, less handling and the sales the
  source gives up, plus the sales served before the best purchase could arrive. Scarce cash
  is priced by the budget row itself, so no shadow price is estimated.
- `core/rebalance.py`: candidates are permissions only; a rescue needs an expiry within 90 days.
- The tenant's "a move must protect at least 150 ETB" is now inside the model. It used to drop
  moves after the solve, when the purchase they had displaced was already gone.
- `core/backtest.py`: one-worker solves stop on work done, not on time, so numbers repeat on any
  machine. The simulation, the baseline and the metrics are untouched.
- `core/demand_dist.py`: a lookup table instead of a sum. Same values (checked to 1e-11).
- Backtest page: a "Transfers between branches" switch. No API change, no migration.

## Bugs found on the way (each has a test)

1. Units still on order counted as spare: a branch with an empty shelf was told to give stock.
2. Units at risk were summed over batches but dated with the earliest expiry.
3. My own first version credited the source with the holding cost it saved, but not with the
   stockouts its surplus prevented. Branches gave away slow, high-margin stock and ran out a month
   later. The first holdout (seeds 50 to 61) exposed it: −716 ± 285 at 40 products. I fixed the
   valuation and took new holdout seeds.

The 90-day rescue horizon comes from year-long replays: 99%, 94% and 89% of the stock predicted to
expire within 30, 60 and 90 days did, but only about half of that predicted 90 to 180 days ahead.

## Solve time: target missed

The brief asked for 1 to 2 seconds on the full catalogue (939 lines). Measured on a shared,
partly loaded machine: model build about 1.5 s plus search 1.8 to 4.1 s, **3.4 to 6.0 s in all**. The
old code took 2.9 to 3.5 s on the same inputs. The marginal value curve took 26 s (old: 29 s). With 4
solver workers instead of 8 an early version did not finish in 12 s, so do not lower `num_workers`.

## Known limits

- Chronic cash shortage: a plan sees one week and values freed cash in full, though the source
  reorders sooner. This is the likely cause of the −406; I have not fixed or proven it.
- One source per destination line and plan.
- `core.expiry` still names "transfer" as the best action for batches more than 90 days from expiry
  (for example Ceftriaxone at Megenagna, 492 days). The plan will not propose those moves.
- `test_plan_is_reproducible` (8 workers) failed once while 8 backtests were running and has passed in
  every run since. I could not reproduce it in 25 attempts and do not know the cause.

## Not checked

- The deployed demo and anything with a live model. After a deploy: run the morning plan once and
  time it on that server, open Buying plan and Approvals, and flip the switch on Backtest.
- The demo tenant's plan has fewer transfers: 22 instead of 35 on 25 December at 60,000 ETB.

## Suggested text for README and PROGRESS (for the tech lead)

- "Transfers between branches": replace "Before buying, it moves stock" with "In the same plan, it
  moves stock when that beats buying: the shelf would empty before a supplier delivers, cash is
  short, or a batch would expire".
- "Optimiser, in two stages": "One CP-SAT model picks at most one way to fill each line: a purchase, a
  transfer or both. It takes about 3 to 6 seconds on the full catalogue."
- Results table, 40 products, default budget (agent / no transfers): stockout days A 23 / 23, all
  49 / 51; lost sales 4,060 / 4,775; fill rate 98.9% / 98.8%; expired 2,303 / 2,303; average
  inventory 103,782 / 104,638; transfer lines and cost 11, 459 / 0, 0; staff hours 55.9 / 52.6; net
  +3,208 / +3,448. Half cash: lost sales 129,378 / 128,769; stockout days 1,149 / 1,198; fill rate
  73.0% / 71.2%; net +19,645 / +21,044.
- "Transfers do not pay for themselves": replace with the Result section above, and drop "the page
  has no toggle". Remove item 1 of "Next".
- PROGRESS lines 90, 91, 187 and 257 to 274 describe the old two stages and numbers.

## Every seed, final code (net against the habit baseline, ETB)

12 products:

| Seed | Default, with | without | Half, with | without |
|---:|---:|---:|---:|---:|
| 42 | 3,692 | 3,892 | 11,165 | 11,133 |
| 1 | 6,439 | 6,591 | 16,208 | 16,018 |
| 2 | 7,188 | 7,287 | 11,922 | 12,142 |
| 3 | 1,712 | 1,755 | 7,231 | 7,984 |
| 4 | 10,329 | 10,374 | 9,072 | 8,989 |
| 5 | 10,420 | 9,463 | 17,124 | 17,234 |
| 6 | 17,120 | 15,394 | 23,479 | 20,959 |
| 7 | 13,043 | 13,870 | 16,012 | 16,164 |
| 8 | 4,283 | 4,418 | 8,448 | 8,890 |
| 9 | 60,251 | 59,704 | 23,871 | 22,541 |
| 10 | 7,836 | 7,497 | 12,286 | 12,396 |
| 11 | 5,305 | 5,563 | 9,148 | 9,360 |
| 12 | 8,194 | 6,706 | 10,784 | 7,492 |
| 13 | 8,739 | 8,570 | 13,896 | 13,529 |
| 14 | 10,192 | 10,091 | 19,891 | 20,117 |
| 15 | 13,764 | 13,804 | 22,384 | 22,425 |
| 50 | −13 | 199 | 862 | 886 |
| 51 | 7,691 | 7,885 | 8,783 | 8,853 |
| 52 | 10,413 | 10,524 | 9,417 | 9,568 |
| 53 | 13,734 | 12,971 | 10,048 | 10,595 |
| 54 | 6,326 | 6,414 | 13,541 | 13,825 |
| 55 | 8,563 | 8,503 | 12,361 | 12,043 |
| 56 | 14,520 | 15,133 | 19,294 | 19,429 |
| 57 | 17,988 | 18,962 | 10,420 | 10,802 |
| 58 | 14,694 | 14,737 | 713 | 812 |
| 59 | 5,709 | 5,242 | 14,956 | 15,451 |
| 60 | 10,479 | 9,503 | 14,988 | 14,934 |
| 61 | 5,311 | 5,621 | 9,059 | 9,174 |
| 62 | 4,576 | 5,144 | 4,833 | 3,550 |
| 63 | 10,582 | 10,897 | 14,928 | 14,575 |
| 64 | 2,559 | 2,724 | 16,499 | 15,679 |
| 65 | 21,951 | 22,389 | 29,165 | 27,688 |
| 66 | 25,264 | 25,442 | 16,247 | 17,006 |
| 67 | 2,861 | 2,861 | 9,683 | 9,680 |
| 68 | 17,390 | 17,735 | 37,494 | 37,826 |
| 69 | −1,119 | −1,555 | 935 | 1,014 |
| 70 | 1,808 | 1,856 | −118 | −70 |
| 71 | 9,950 | 10,008 | 8,948 | 9,085 |
| 72 | 11,575 | 8,692 | 13,860 | 14,411 |
| 73 | 17,878 | 18,522 | 15,555 | 15,744 |

40 products:

| Seed | Default, with | without | Half, with | without |
|---:|---:|---:|---:|---:|
| 42 | 3,208 | 3,448 | 19,645 | 21,044 |
| 1 | 7,151 | 7,190 | 28,434 | 28,303 |
| 2 | 7,326 | 7,377 | 19,730 | 20,267 |
| 3 | 1,913 | 2,099 | 19,056 | 19,434 |
| 4 | 6,870 | 6,851 | 14,907 | 15,179 |
| 5 | 8,789 | 8,412 | 21,056 | 21,674 |
| 6 | 8,344 | 8,436 | 23,559 | 23,688 |
| 7 | 9,082 | 9,414 | 19,828 | 21,349 |
| 8 | 6,675 | 6,530 | 15,248 | 16,385 |
| 9 | 31,785 | 32,340 | 30,325 | 29,952 |
| 50 | 2,723 | 2,894 | 13,418 | 14,596 |
| 51 | 6,935 | 7,589 | 14,759 | 16,723 |
| 52 | 5,962 | 5,077 | 17,565 | 17,676 |
| 53 | 8,481 | 8,860 | 16,539 | 17,145 |
| 54 | 6,400 | 6,632 | 11,204 | 12,969 |
| 55 | 2,324 | 2,435 | 15,098 | 15,083 |
| 56 | 8,039 | 8,928 | 16,515 | 15,893 |
| 57 | 13,319 | 13,121 | 4,778 | 3,626 |
| 58 | 19,167 | 19,252 | 14,758 | 13,989 |
| 59 | 6,442 | 6,191 | 23,512 | 23,995 |
| 62 | 12,127 | 12,966 | 16,239 | 16,880 |
| 63 | 10,886 | 11,295 | 16,984 | 16,554 |
| 64 | 7,188 | 7,079 | 25,109 | 24,106 |
| 65 | 15,012 | 16,067 | 20,786 | 23,586 |
| 66 | 14,638 | 14,372 | 22,372 | 20,588 |
| 67 | 4,103 | 4,193 | 21,608 | 21,961 |
| 68 | 11,127 | 10,765 | 19,551 | 19,769 |
| 69 | 3,597 | 1,446 | 15,890 | 16,540 |
| 70 | 2,950 | 3,103 | 10,361 | 11,109 |
| 71 | 14,764 | 14,894 | 13,576 | 14,530 |
