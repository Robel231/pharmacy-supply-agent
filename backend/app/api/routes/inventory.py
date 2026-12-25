"""Stock and demand per product and branch. Branch staff see their own branch only."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import CtxDep, UserDep
from app.api.schemas_inventory import InventoryDetailOut, InventoryPageOut
from app.core.stock_status import StockStatus
from app.models.enums import UserRole
from app.services import inventory
from app.services.auth import AuthUser
from app.timeutil import eat_date

router = APIRouter(tags=["inventory"])


def _staff_branch(user: AuthUser) -> int | None:
    return user.branch_id if user.role != UserRole.OWNER else None


@router.get("/inventory", response_model=InventoryPageOut)
def list_inventory(
    user: UserDep,
    ctx: CtxDep,
    branch_id: int | None = None,
    q: Annotated[str, Query(max_length=100, description="Words in the name or SKU")] = "",
    abc: Annotated[str, Query(pattern="^([ABC][XYZ]?)?$", description="A, or AX")] = "",
    status_: Annotated[StockStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> inventory.InventoryPage:
    """One row per product and branch, highest stockout risk first. For branch staff
    `branch_id` is always their own branch, whatever they ask for."""
    own = _staff_branch(user)
    return inventory.list_inventory(
        ctx,
        eat_date(ctx.now),
        branch_id=branch_id if own is None else own,
        q=q,
        abc=abc,
        status=status_,
        limit=limit,
        offset=offset,
    )


@router.get("/inventory/{product_id}/{branch_id}", response_model=InventoryDetailOut)
def get_inventory_line(
    product_id: int, branch_id: int, user: UserDep, ctx: CtxDep
) -> inventory.InventoryDetail:
    """Batches, open orders and transfers, the demand forecast with what drives it, and
    what the latest morning plan did with this line."""
    own = _staff_branch(user)
    detail = None
    if own is None or own == branch_id:
        detail = inventory.inventory_detail(ctx, eat_date(ctx.now), product_id, branch_id)
    if detail is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such product at this branch")
    return detail
