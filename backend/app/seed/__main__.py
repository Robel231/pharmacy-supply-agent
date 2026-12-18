"""`python -m app.seed --seed 42`: load the deterministic demo tenant "Selam Pharmacy".

History ends yesterday (Africa/Addis_Ababa) unless `--end-date` is given; the same seed
and end date always produce the same data."""

from __future__ import annotations

import argparse
import time
from datetime import date, timedelta

from app.seed.generator import generate
from app.seed.loader import load
from app.timeutil import today_eat


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--end-date", type=date.fromisoformat, default=None,
                        help="last day of sales history (default: yesterday, EAT)")  # fmt: skip
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--products", type=int, default=None, help="limit the catalogue")
    args = parser.parse_args()
    end = args.end_date or (today_eat() - timedelta(days=1))
    t0 = time.perf_counter()
    data = generate(seed=args.seed, end=end, days=args.days, product_limit=args.products)
    t1 = time.perf_counter()
    tid, counts = load(data)
    t2 = time.perf_counter()
    print(f"Seeded tenant 'Selam Pharmacy' ({tid}), seed {args.seed}")
    print(f"  sales history {data.start} to {data.end}")
    for table, n in counts.items():
        print(f"  {table:<20} {n:>8,}")
    print(f"generated in {t1 - t0:.1f}s, loaded in {t2 - t1:.1f}s")


if __name__ == "__main__":
    main()
