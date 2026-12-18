"""Transfer orders: one per route, small lines dropped unless they rescue stock, capped."""

from __future__ import annotations

from app.core.transfer_orders import TransferLineIn, group_transfers

ETB = 100


def line(
    pid: int, src: int, dst: int, protected: int, kind: str = "excess", rescued: int = 0
) -> TransferLineIn:
    return TransferLineIn(pid, src, dst, 10, kind, protected * ETB, protected * ETB // 3, 50 * ETB,
                          rescued * ETB)  # fmt: skip


def test_one_order_per_route() -> None:
    lines = [line(i, a, b, 500) for i, (a, b) in enumerate(
        [(1, 2), (1, 2), (2, 1), (1, 3), (3, 2), (2, 3), (3, 1), (3, 1)])]  # fmt: skip
    orders = group_transfers(lines, min_protected=150 * ETB, max_lines=25)
    routes = {(o.from_branch, o.to_branch) for o in orders}
    assert len(orders) == len(routes) == 6
    assert sum(len(o.lines) for o in orders) == 8


def test_small_lines_dropped_unless_expiry_rescue() -> None:
    lines = [
        line(1, 1, 2, 100),
        line(2, 1, 2, 40, "expiry_rescue", rescued=300),
        line(3, 1, 2, 200),
    ]
    (o,) = group_transfers(lines, min_protected=150 * ETB, max_lines=25)
    assert {ln.product_id for ln in o.lines} == {2, 3}
    assert [ln.product_id for ln in o.dropped_below_minimum] == [1]
    # the rescue ranks by protected sales plus the write-off it avoids
    assert o.lines[0].product_id == 2


def test_cap_keeps_the_most_valuable_lines() -> None:
    lines = [line(i, 1, 2, 200 + i) for i in range(40)]
    (o,) = group_transfers(lines, min_protected=150 * ETB, max_lines=25)
    assert len(o.lines) == 25 and len(o.dropped_over_cap) == 15
    assert min(ln.protected_sales for ln in o.lines) > max(
        ln.protected_sales for ln in o.dropped_over_cap
    )


def test_totals_and_both_protected_numbers() -> None:
    (o,) = group_transfers([line(1, 1, 2, 300), line(2, 1, 2, 600)], min_protected=0, max_lines=25)
    assert o.units == 20
    assert o.value == 2 * 10 * 50 * ETB
    assert o.protected_sales == 900 * ETB
    assert o.protected_margin == (300 * ETB // 3) + (600 * ETB // 3)


def test_route_with_nothing_left_is_not_an_order() -> None:
    assert group_transfers([line(1, 1, 2, 10)], min_protected=150 * ETB, max_lines=25) == []
    assert group_transfers([], min_protected=0, max_lines=25) == []
    zero = TransferLineIn(1, 1, 2, 0, "excess", 999 * ETB, 0, 1)
    assert group_transfers([zero], min_protected=0, max_lines=25) == []
