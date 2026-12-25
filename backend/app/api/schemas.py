"""Response and request models of the API. The frontend client is generated from the
OpenAPI schema, so every endpoint returns one of these. Money is integer santim
(1 ETB = 100 santim) unless a field name says `_etb`; times are UTC ISO 8601; dates
are Addis Ababa days."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    ActionKind,
    ActionStatus,
    JobStatus,
    MailDirection,
    POStatus,
    QuoteStatus,
    RFQStatus,
    TransferStatus,
    UserRole,
)


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ------------------------------------------------------------------- auth


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class Me(Model):
    user_id: int
    tenant_id: str
    tenant_name: str
    full_name: str
    email: str
    role: UserRole
    branch_id: int | None
    branch_name: str | None


# ------------------------------------------------------------------- plan


class Alternative(Model):
    supplier_id: int
    supplier: str
    unit_cost: float = Field(description="Landed cost per unit, santim")
    reason: str


class Why(Model):
    position: int = Field(description="On hand + on order - expected to expire, units")
    target_stock: float
    reorder_point: float
    need_units: int
    cover_days_after: float | None
    binding: list[str]
    risk_cost: int
    expiry_risk_per_unit: float
    alternatives: list[Alternative]


class LineMeta(Model):
    product_id: int
    product: str
    generic: str
    branch_id: int
    branch: str
    daily_mean: float
    unit_margin_weighted: float
    abc: str | None
    xyz: str | None
    wape: float | None
    is_controlled: bool
    is_essential: bool


class PlanLine(LineMeta):
    supplier_id: int
    supplier: str
    packs: int
    pack_size: int
    units: int
    price_per_pack: int
    tier_min_packs: int
    cost: int
    protected_units: float
    protected_sales: int = Field(description="Expected sales this line serves, santim")
    protected_margin: int = Field(description="Gross margin on those sales, santim")
    why: Why


class PlanTransfer(Model):
    product_id: int
    product: str
    from_branch_id: int
    from_branch: str
    to_branch_id: int
    to_branch: str
    units: int
    kind: str
    handling_cost: int
    unit_cost: int
    protected_sales: int
    protected_margin: int
    rescued_value: int


class DeferredLine(LineMeta):
    need_units: int
    reason: str
    best_supplier_id: int | None
    best_supplier: str
    cost_of_first_order: int
    value_per_birr: float


class CurveProduct(Model):
    product_id: int
    product: str
    extra_protected_sales: int


class CurvePoint(Model):
    budget: int
    spend: int
    protected_sales: int
    protected_margin: int
    status: str
    top_products: list[CurveProduct]


class NextMoney(Model):
    extra_sales: int
    extra_margin: int
    products: list[str]


class PlanRunSummary(Model):
    id: int
    kind: str
    plan_date: date
    status: str
    weekly_budget: int
    committed: int
    budget: int
    spend: int
    needs: int | None
    protected_sales: int
    protected_margin: int
    solve_seconds: float
    notes: str
    parent_po_id: int | None
    created_at: datetime
    lines_count: int
    transfers_count: int
    deferred_count: int
    next_10k: NextMoney | None


class PlanRunOut(PlanRunSummary):
    lines: list[PlanLine]
    transfers: list[PlanTransfer]
    deferred: list[DeferredLine]
    curve: list[CurvePoint]
    summary: dict[str, Any]


class WhatIfIn(BaseModel):
    budget_etb: float = Field(gt=0, le=10_000_000)


class RunPlanIn(BaseModel):
    force: bool = Field(default=False, description="Re-plan even if today's plan exists")


class ExplainIn(BaseModel):
    plan_run_id: int
    product_id: int
    branch_id: int


class ExplainOut(Model):
    text: str
    facts: dict[str, Any]


class BriefingOut(Model):
    audience: str = Field(description="owner, or branch:<id>")
    headline: str
    text: str
    items: list[str]
    plan_run_id: int
    plan_date: date


# ---------------------------------------------------------------- actions


class PolicyReasonOut(Model):
    code: str
    message: str
    effect: str


class ActionOut(Model):
    id: int
    kind: ActionKind
    status: ActionStatus
    summary: str
    value: int
    policy_decision: str | None
    policy_reasons: list[PolicyReasonOut]
    created_by: str
    created_at: datetime
    executed_at: datetime | None
    error: str | None
    payload: dict[str, Any]


class ApprovalOut(Model):
    user_id: int | None
    decision: str
    channel: str
    comment: str
    created_at: datetime


class AuditOut(Model):
    id: int
    event: str
    action_id: int | None
    inputs: dict[str, Any]
    reasoning_summary: str
    tool_calls: list[Any]
    policy_decision: str | None
    approver_id: int | None
    tokens_in: int
    tokens_out: int
    cost_usd_micros: int
    created_at: datetime


class ActionDetail(ActionOut):
    approvals: list[ApprovalOut]
    audit: list[AuditOut]


class DecisionIn(BaseModel):
    comment: str = Field(default="", max_length=500)


# ----------------------------------------------------------------- orders


class MailOut(Model):
    id: int
    direction: MailDirection
    from_addr: str
    to_addr: str
    subject: str
    body: str
    message_id: str
    thread_id: str
    ref: str
    parsed: dict[str, Any] | None
    created_at: datetime


class OrderLineOut(Model):
    id: int
    product_id: int
    product: str
    packs: int
    pack_size: int
    price_per_pack: int
    qty_confirmed: int | None
    qty_received: int | None
    protected_sales: int
    protected_margin: int
    replanned: bool
    quote_id: int | None


class OrderOut(Model):
    id: int
    reference: str
    supplier_id: int
    supplier: str
    branch_id: int
    branch: str
    status: POStatus
    origin: str
    total_value: int
    plan_run_id: int | None
    parent_po_id: int | None
    created_at: datetime
    approved_at: datetime | None
    sent_at: datetime | None
    confirmed_at: datetime | None
    expected_at: datetime | None
    notes: str


class OrderEventOut(Model):
    id: int
    event_type: str
    from_status: str | None
    to_status: str
    actor: str
    payload: dict[str, Any]
    created_at: datetime


class OrderDetail(OrderOut):
    lines: list[OrderLineOut]
    events: list[OrderEventOut]
    mail: list[MailOut]


# -------------------------------------------------------------- transfers


class TransferLineOut(Model):
    id: int
    product_id: int
    product: str
    qty: int
    protected_sales: int
    protected_margin: int


class TransferOrderOut(Model):
    id: int
    reference: str
    from_branch_id: int
    from_branch: str
    to_branch_id: int
    to_branch: str
    status: TransferStatus
    lines: int
    units: int
    value: int
    protected_sales: int
    protected_margin: int
    dropped_lines: int
    plan_run_id: int | None
    created_at: datetime
    dispatched_at: datetime | None
    received_at: datetime | None


class TransferOrderDetail(TransferOrderOut):
    items: list[TransferLineOut]


class ReceiveOut(Model):
    transfer_order: TransferOrderOut
    moved_units: int
    short_units: int


# --------------------------------------------------------------- sourcing


class QuoteOut(Model):
    id: int
    product_id: int
    product: str
    price_per_pack: int
    pack_size: int
    qty_available_packs: int | None
    lead_time_days: int | None
    batch_expiry: date | None
    valid_until: date | None
    round: int
    status: QuoteStatus
    created_at: datetime


class RFQLineOut(Model):
    product_id: int
    product: str
    qty_packs: int
    pack_size: int
    reference_unit_price: int


class RFQOut(Model):
    id: int
    reference: str
    sourcing_ref: str
    supplier_id: int
    supplier: str
    status: RFQStatus
    round: int
    sent_at: datetime | None
    due_at: datetime | None
    plan_run_id: int | None
    lines: list[RFQLineOut]
    quotes: list[QuoteOut]


class AwardOut(Model):
    sourcing_ref: str
    purchase_order_ids: list[int]


# -------------------------------------------------------------- suppliers


class SupplierOut(Model):
    supplier_id: int
    supplier: str
    email: str
    persona: str
    preferred: bool
    promised_lead_time_days: int
    min_order_value: int
    deliveries: int
    on_time_rate: float
    fill_rate: float
    lead_time_mean: float
    lead_time_std: float
    short_dated_rate: float
    quotes: int
    price_index: float | None
    response_hours_median: float | None
    score: float


# ------------------------------------------------------------------- chat


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)


class ToolCallOut(Model):
    name: str
    args: dict[str, Any]
    result: dict[str, Any] | None = None


class ChatOut(Model):
    conversation_id: str
    answer: str
    tool_calls: list[ToolCallOut]
    tokens_in: int
    tokens_out: int


class ChatStart(BaseModel):
    type: Literal["start"]
    conversation_id: str


class ChatToolStart(BaseModel):
    type: Literal["tool_start"]
    index: int
    name: str
    args: dict[str, Any]


class ChatToolEnd(BaseModel):
    type: Literal["tool_end"]
    index: int
    result: dict[str, Any]
    ms: int


class ChatText(BaseModel):
    type: Literal["text"]
    delta: str


class ChatTextReset(BaseModel):
    """Drop the text shown so far: it was a remark before a tool call, or an attempt
    that is being made again."""

    type: Literal["text_reset"]


class ChatDone(BaseModel):
    """The answer as saved. It replaces the text streamed before it."""

    type: Literal["done"]
    reply: ChatOut


class ChatFailed(BaseModel):
    """Nothing was saved; the question can be asked again."""

    type: Literal["error"]
    message: str


ChatEvent = Annotated[
    ChatStart | ChatToolStart | ChatToolEnd | ChatText | ChatTextReset | ChatDone | ChatFailed,
    Field(discriminator="type"),
]


class ChatMessageOut(Model):
    id: int
    role: Literal["user", "assistant"]
    content: str
    tool_calls: list[ToolCallOut]
    created_at: datetime


# ------------------------------------------------------------- operations


class UsageRow(Model):
    purpose: str
    model: str
    calls: int
    cached_calls: int
    errors: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_ms_mean: float


class UsageOut(Model):
    days: int
    calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    rows: list[UsageRow]


class SettingsOut(Model):
    weekly_budget: int
    autonomy_level: int
    auto_order_value_limit: int
    rfq_value_limit: int
    price_rise_approval_pct: float
    price_drop_approval_pct: float
    counter_offer_threshold_pct: float
    counter_offer_max_rounds: int
    essential_weight: float
    min_sell_margin_days: int
    review_period_days: int
    transfer_min_protected: int
    transfer_max_lines_per_route: int
    price_stale_days: int
    rfq_response_hours: int
    follow_up_after_hours: int
    max_follow_ups: int
    late_grace_days: int
    service_levels: dict[str, Any]


class SettingsIn(BaseModel):
    weekly_budget: int | None = Field(default=None, ge=0, le=10_000_000_00)
    autonomy_level: int | None = Field(default=None, ge=0, le=2)
    auto_order_value_limit: int | None = Field(default=None, ge=0)
    rfq_value_limit: int | None = Field(default=None, ge=0)
    price_rise_approval_pct: float | None = Field(default=None, ge=0, le=100)
    price_drop_approval_pct: float | None = Field(default=None, ge=1, le=100)
    counter_offer_threshold_pct: float | None = Field(default=None, ge=0, le=100)
    counter_offer_max_rounds: int | None = Field(default=None, ge=0, le=5)
    essential_weight: float | None = Field(default=None, ge=1, le=5)
    min_sell_margin_days: int | None = Field(default=None, ge=0, le=365)
    transfer_min_protected: int | None = Field(default=None, ge=0)
    transfer_max_lines_per_route: int | None = Field(default=None, ge=1, le=200)
    price_stale_days: int | None = Field(default=None, ge=1, le=365)
    rfq_response_hours: int | None = Field(default=None, ge=1, le=168)
    follow_up_after_hours: int | None = Field(default=None, ge=1, le=168)
    max_follow_ups: int | None = Field(default=None, ge=0, le=5)
    late_grace_days: int | None = Field(default=None, ge=0, le=14)


class JobOut(Model):
    id: int
    name: str
    period: str
    status: JobStatus
    attempts: int
    max_attempts: int
    run_after: datetime
    finished_at: datetime | None
    last_error: str | None
    payload: dict[str, Any]
    created_at: datetime


class EnqueueOut(Model):
    name: str
    enqueued: dict[str, int | None] = Field(
        description="tenant id -> job id (None: already queued)"
    )
    ran: list[JobStatus]


# ------------------------------------------------------------------- phase 3: recalls


class RecallOut(Model):
    id: int
    source: str
    external_id: str
    ingredient: str
    product_description: str
    lot_numbers: list[Any]
    classification: str
    reason: str
    published_on: date | None
    matched_batches: int = 0
    quarantined_batches: int = 0


class RecallHitOut(BaseModel):
    match_id: int
    batch_id: int
    product_id: int
    product_name: str
    branch_id: int
    branch_name: str
    supplier_id: int | None
    lot_number: str
    expiry_date: date
    qty: int
    value: int
    match_type: str
    match_status: str
    batch_status: str


class RecallPollIn(BaseModel):
    since: date | None = None
    terms: list[str] | None = Field(default=None, max_length=20)


class RecallPollOut(BaseModel):
    fetched: int
    new_recalls: int
    matched_batches: int
    quarantined: int
    to_review: int
    returns_drafted: int
    errors: list[str]


# -------------------------------------------------------------------- phase 3: expiry


class ExpiryActionOut(BaseModel):
    kind: str
    value: int
    units: int
    deadline: date | None
    # The plan does not act on it before this day: the forecast is too uncertain until then.
    not_before: date | None = None


class ExpiryRiskOut(BaseModel):
    batch_id: int
    product_id: int
    product_name: str
    branch_id: int
    branch_name: str
    lot_number: str
    qty: int
    expiry_date: date
    days_left: int
    p_sell_all: float
    expected_unsold: float
    value_at_risk: int
    supplier_id: int | None
    supplier_name: str | None
    return_deadline: date | None
    return_days_left: int | None
    actions: list[ExpiryActionOut]


# ------------------------------------------------------------------ phase 3: backtest


class BacktestArmOut(BaseModel):
    stockout_days_a: int
    stockout_days: int
    lost_units: int
    lost_sales_value: int
    lost_margin: int
    sales_value: int
    fill_rate: float
    expired_units: int
    expired_value: int
    avg_inventory_value: int
    end_inventory_value: int
    purchase_spend: int
    supplier_orders: int
    order_lines: int
    transfer_lines: int
    transfer_cost: int
    deliveries: int
    staff_hours: float


class BacktestSavingsOut(BaseModel):
    lost_sales_avoided: int
    lost_margin_avoided: int
    expired_value_avoided: int
    inventory_freed: int
    holding_cost_saved: int
    transfer_cost: int
    staff_hours_saved: float
    total_money: int


class BacktestDayOut(BaseModel):
    day: date
    agent_inventory: int
    baseline_inventory: int
    agent_lost_sales: int
    baseline_lost_sales: int
    agent_expired: int
    baseline_expired: int


class BacktestOut(BaseModel):
    window_start: date
    window_days: int
    lines: int
    products: int
    weekly_budget: int
    service_levels: dict[str, float]
    agent: BacktestArmOut
    baseline: BacktestArmOut
    savings: BacktestSavingsOut
    daily: list[BacktestDayOut]
    agent_weekly_spend: list[int]
    baseline_weekly_spend: list[int]
    prepare_seconds: float
    run_seconds: float
    cached: bool


# ----------------------------------------------------------------- phase 3: receiving


class ReceivingIssueOut(BaseModel):
    kind: str
    severity: str
    money_impact: int
    units: int
    detail: str


class ReceivingLineOut(BaseModel):
    line_no: int
    product_text: str
    product_id: int | None
    match_confidence: str | None
    relation: str
    po_line_id: int | None
    units_billed: int
    units_received: int
    price_per_pack: int
    agreed_price_per_pack: int | None
    lot: str | None
    expiry: date | None
    shelf_life_days: int | None
    suggested_units_to_book: int
    status: str
    issues: list[ReceivingIssueOut]


class ReceivingClaimOut(BaseModel):
    kind: str
    remedy: str
    po_line_id: int | None
    invoice_line_no: int | None
    units: int
    amount: int
    description: str


class ReceivingOut(BaseModel):
    po_id: int
    po_reference: str
    status: str
    invoice_total: int
    credit_claimed: int
    goods_claimed_value: int
    payable_after_claims: int
    issue_counts: dict[str, int]
    lines: list[ReceivingLineOut]
    claims: list[ReceivingClaimOut]
    arithmetic_issues: list[str]
    extraction: dict[str, Any]
    batch_ids: list[int] = []
    claim_action_id: int | None = None
