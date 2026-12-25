"""Response models of the inventory endpoints. Same conventions as `app.api.schemas`:
money is integer santim, dates are Addis Ababa days, quantities are product units."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.api.schemas import DeferredLine, Model, PlanLine, PlanTransfer
from app.core.stock_status import StockStatus
from app.models.enums import POStatus, TransferStatus

EventKind = Literal["holiday", "fasting", "season", "weather"]


class InventoryLineOut(Model):
    product_id: int
    product: str
    generic: str
    sku: str
    category: str
    unit: str = Field(description="What one unit is, e.g. strip or bottle")
    is_essential: bool
    is_controlled: bool
    branch_id: int
    branch: str
    abc: Literal["A", "B", "C"]
    xyz: Literal["X", "Y", "Z"]
    status: StockStatus
    stockout_risk: float = Field(
        description="Chance of running out before an order placed today arrives, 0 to 1"
    )
    on_hand: int = Field(description="Usable units: not quarantined, not expired")
    on_order: int = Field(description="Units still to come on approved and open orders")
    quarantined: int
    expected_to_expire: int = Field(description="Units on hand not expected to sell in time")
    position: int = Field(description="On hand + on order - expected to expire")
    daily_mean: float = Field(description="Forecast units a day, as the plan used it")
    days_of_cover: float | None = Field(description="On hand / daily demand; null at no demand")
    reorder_point: float
    target_stock: float
    nearest_expiry: date | None
    stock_value: int = Field(description="Usable stock at cost, santim")
    daily_sales_value: int = Field(description="Forecast sales a day at price, santim")


class StatusCounts(Model):
    out: int
    below_reorder: int
    ok: int
    overstocked: int


class InventoryPageOut(Model):
    rows: list[InventoryLineOut]
    total: int = Field(description="Lines matching every filter")
    counts: StatusCounts = Field(description="Lines per status, before the status filter")
    stock_value: int = Field(description="Stock at cost of the counted lines, santim")
    forecast_as_of: date = Field(description="Day the forecasts and policies were computed")
    sales_through: date | None = Field(description="Last day with recorded sales")


class BatchLineOut(Model):
    batch_id: int
    lot_number: str
    expiry_date: date
    days_left: int
    qty: int
    status: Literal["available", "quarantined", "expired"]
    supplier: str | None
    received_at: datetime
    value: int
    expected_unsold: float | None = Field(description="Null when the batch cannot be sold")


class OpenOrderLineOut(Model):
    po_id: int
    reference: str
    supplier: str
    status: POStatus
    units: int = Field(description="Units still to arrive")
    expected_at: datetime | None
    counted: bool = Field(description="Whether `on_order` includes it (drafts are not)")


class OpenTransferLineOut(Model):
    transfer_order_id: int
    reference: str
    direction: Literal["in", "out"]
    other_branch: str
    status: TransferStatus
    units: int


class SalesDayOut(Model):
    day: date
    units: int | None = Field(description="Null when the branch recorded no sales that day")
    stocked_out: bool


class ForecastDayOut(Model):
    day: date
    mean: float
    low: float = Field(description="10th percentile of the day's demand")
    high: float = Field(description="90th percentile of the day's demand")


class DemandEventOut(Model):
    key: str
    kind: EventKind
    name: str
    start: date
    end: date
    multiplier: float = Field(description="Learned effect on this product's daily demand")


class LineForecastOut(Model):
    made_on: date
    method: Literal["holt", "fallback", "zero"]
    history: list[SalesDayOut]
    days: list[ForecastDayOut]
    weekday_profile: list[float] = Field(description="Monday first; 1.0 is an average day")
    events: list[DemandEventOut]
    drivers: list[DemandEventOut] = Field(
        description="The events from today on, strongest effect first"
    )
    recent_daily_mean: float | None = Field(
        description="Average of the last 28 days, without unrecorded and stocked-out days"
    )
    wape: float | None = Field(description="Daily forecast error on a 28-day holdout")
    wape_weekly: float | None = Field(description="Weekly forecast error on the same holdout")
    summary: str = Field(description="What drives the forecast, in words")


class LinePlanOut(Model):
    plan_run_id: int
    plan_date: date
    is_today: bool
    outcome: Literal["buy", "transfer", "deferred", "none"]
    reason: str
    buy: PlanLine | None
    deferred: DeferredLine | None
    transfers: list[PlanTransfer]


class InventoryDetailOut(Model):
    line: InventoryLineOut
    strength: str
    form: str
    unit_cost: int
    unit_price: int
    service_level: float
    safety_stock: float
    cover_period_days: float = Field(description="Lead time + review period, days")
    batches: list[BatchLineOut]
    orders: list[OpenOrderLineOut]
    transfers: list[OpenTransferLineOut]
    forecast: LineForecastOut
    plan: LinePlanOut | None
    sales_through: date | None
