"""Suppliers, their price lists and delivery history; orders, quotes and transfers."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import BigInteger, Date, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin, fk, ref_fk, str_enum
from app.models.enums import POStatus, QuoteStatus, RFQStatus, SupplierPersona, TransferStatus


class Supplier(Base, IdMixin, TenantMixin, TimestampMixin):
    """A wholesaler. `min_order_value` applies per order (per branch delivery).
    Returns are accepted until `return_window_days` before a batch's expiry, credited
    at `return_credit_pct` of cost. `min_shelf_life_days` is the remaining shelf life
    the supplier guarantees on delivery."""

    __tablename__ = "suppliers"

    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(254))
    phone: Mapped[str] = mapped_column(String(32), default="")
    persona: Mapped[SupplierPersona] = mapped_column(str_enum(SupplierPersona))
    persona_notes: Mapped[str] = mapped_column(Text, default="")
    lead_time_promised_days: Mapped[int] = mapped_column(Integer)
    min_order_value: Mapped[int] = mapped_column(BigInteger)
    return_window_days: Mapped[int] = mapped_column(Integer)
    return_credit_pct: Mapped[float] = mapped_column(Float, default=90.0)
    min_shelf_life_days: Mapped[int] = mapped_column(Integer)
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=30)
    is_preferred: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)


class SupplierProduct(Base, IdMixin, TenantMixin, TimestampMixin):
    """One supplier's offer for one product. `pack_size` is product units per supplier
    pack; prices are santim per pack; `price_breaks` is a list of
    `{"min_packs": int, "price_per_pack": int}` (all-units discounts)."""

    __tablename__ = "supplier_products"
    __table_args__ = (UniqueConstraint("supplier_id", "product_id"),)

    supplier_id: Mapped[int] = fk("suppliers.id")
    product_id: Mapped[int] = fk("products.id")
    supplier_sku: Mapped[str] = mapped_column(String(64), default="")
    pack_size: Mapped[int] = mapped_column(Integer)
    moq_packs: Mapped[int] = mapped_column(Integer, default=1)
    price_per_pack: Mapped[int] = mapped_column(BigInteger)
    price_breaks: Mapped[list[Any]] = mapped_column(default=list)
    is_available: Mapped[bool] = mapped_column(default=True)
    price_updated_at: Mapped[datetime]


class SupplierDelivery(Base, IdMixin, TenantMixin, TimestampMixin):
    """History of past order lines and how they were delivered (scorecard basis)."""

    __tablename__ = "supplier_deliveries"

    supplier_id: Mapped[int] = fk("suppliers.id")
    product_id: Mapped[int] = fk("products.id")
    branch_id: Mapped[int] = fk("branches.id")
    ordered_at: Mapped[datetime]
    promised_at: Mapped[datetime]
    delivered_at: Mapped[datetime | None]
    qty_ordered: Mapped[int] = mapped_column(Integer)
    qty_delivered: Mapped[int] = mapped_column(Integer)
    short_dated: Mapped[bool] = mapped_column(default=False)
    unit_cost: Mapped[int] = mapped_column(BigInteger, default=0)


class PurchaseOrder(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("tenant_id", "reference"),)

    reference: Mapped[str] = mapped_column(String(32))
    supplier_id: Mapped[int] = fk("suppliers.id")
    branch_id: Mapped[int] = fk("branches.id")
    status: Mapped[POStatus] = mapped_column(str_enum(POStatus), default=POStatus.DRAFT)
    total_value: Mapped[int] = mapped_column(BigInteger, default=0)
    expected_at: Mapped[datetime | None]
    sent_at: Mapped[datetime | None]
    thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    follow_up_count: Mapped[int] = mapped_column(Integer, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")
    # Where the order came from: plan (price list), award (after quotes), replan
    # (missing lines of a short or late order), manual.
    origin: Mapped[str] = mapped_column(String(16), default="plan")
    plan_run_id: Mapped[int | None] = ref_fk("plan_runs.id")
    parent_po_id: Mapped[int | None] = ref_fk("purchase_orders.id")
    approved_at: Mapped[datetime | None]
    confirmed_at: Mapped[datetime | None]
    # Last message to or from the supplier about this order (drives follow-ups).
    last_contact_at: Mapped[datetime | None]


class POLine(Base, IdMixin, TenantMixin):
    """`packs` and `qty_*` are in supplier packs and product units respectively:
    `qty_confirmed` and `qty_received` count units, so a partial pack is visible."""

    __tablename__ = "po_lines"

    po_id: Mapped[int] = fk("purchase_orders.id")
    product_id: Mapped[int] = fk("products.id")
    packs: Mapped[int] = mapped_column(Integer)
    pack_size: Mapped[int] = mapped_column(Integer)
    price_per_pack: Mapped[int] = mapped_column(BigInteger)
    qty_confirmed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    qty_received: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_id: Mapped[int | None] = ref_fk("quotes.id")
    protected_sales: Mapped[int] = mapped_column(BigInteger, default=0)
    protected_margin: Mapped[int] = mapped_column(BigInteger, default=0)
    replanned: Mapped[bool] = mapped_column(default=False)


class POEvent(Base, IdMixin, TenantMixin, TimestampMixin):
    """Every order state transition (and timeout) is one row."""

    __tablename__ = "po_events"

    po_id: Mapped[int] = fk("purchase_orders.id")
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32))
    event_type: Mapped[str] = mapped_column(String(48))
    actor: Mapped[str] = mapped_column(String(64), default="agent")
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)


class RFQ(Base, IdMixin, TenantMixin, TimestampMixin):
    """A request for quotes sent to one supplier (one round of negotiation)."""

    __tablename__ = "rfqs"

    reference: Mapped[str] = mapped_column(String(32), index=True)
    supplier_id: Mapped[int] = fk("suppliers.id")
    branch_id: Mapped[int | None] = fk("branches.id", nullable=True)
    status: Mapped[RFQStatus] = mapped_column(str_enum(RFQStatus), default=RFQStatus.DRAFT)
    round: Mapped[int] = mapped_column(Integer, default=1)
    sent_at: Mapped[datetime | None]
    due_at: Mapped[datetime | None]
    thread_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # One sourcing event asks several suppliers for the same lines: they share this.
    sourcing_ref: Mapped[str] = mapped_column(String(32), default="", index=True)
    plan_run_id: Mapped[int | None] = ref_fk("plan_runs.id")
    last_contact_at: Mapped[datetime | None]
    follow_up_count: Mapped[int] = mapped_column(Integer, default=0)


class RFQLine(Base, IdMixin, TenantMixin):
    """`qty_packs` is in this supplier's packs. `branch_units` is the plan's need per
    branch in product units (`{"<branch_id>": units}`), used to split the award into
    one order per branch. `reference_unit_price` is the best recent price per unit
    (santim) the counter-offer threshold is measured against."""

    __tablename__ = "rfq_lines"

    rfq_id: Mapped[int] = fk("rfqs.id")
    product_id: Mapped[int] = fk("products.id")
    qty_packs: Mapped[int] = mapped_column(Integer)
    pack_size: Mapped[int] = mapped_column(Integer, default=1)
    branch_units: Mapped[dict[str, Any]] = mapped_column(default=dict)
    reference_unit_price: Mapped[int] = mapped_column(BigInteger, default=0)


class Quote(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "quotes"

    rfq_id: Mapped[int | None] = fk("rfqs.id", nullable=True)
    supplier_id: Mapped[int] = fk("suppliers.id")
    product_id: Mapped[int] = fk("products.id")
    price_per_pack: Mapped[int] = mapped_column(BigInteger)
    pack_size: Mapped[int] = mapped_column(Integer)
    qty_available_packs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batch_expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    round: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[QuoteStatus] = mapped_column(str_enum(QuoteStatus), default=QuoteStatus.RECEIVED)
    source_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")


class TransferOrder(Base, IdMixin, TenantMixin, TimestampMixin):
    """All transfer lines on one route (from one branch to another) from one plan: the
    unit branch staff pack, approve and confirm on arrival."""

    __tablename__ = "transfer_orders"
    __table_args__ = (UniqueConstraint("tenant_id", "reference"),)

    reference: Mapped[str] = mapped_column(String(32))
    plan_run_id: Mapped[int | None] = ref_fk("plan_runs.id")
    from_branch_id: Mapped[int] = fk("branches.id")
    to_branch_id: Mapped[int] = fk("branches.id")
    status: Mapped[TransferStatus] = mapped_column(
        str_enum(TransferStatus), default=TransferStatus.PROPOSED
    )
    lines: Mapped[int] = mapped_column(Integer, default=0)
    units: Mapped[int] = mapped_column(Integer, default=0)
    value: Mapped[int] = mapped_column(BigInteger, default=0)  # stock moved, at cost
    protected_sales: Mapped[int] = mapped_column(BigInteger, default=0)
    protected_margin: Mapped[int] = mapped_column(BigInteger, default=0)
    dropped_lines: Mapped[int] = mapped_column(Integer, default=0)
    dispatched_at: Mapped[datetime | None]
    received_at: Mapped[datetime | None]
    received_by: Mapped[int | None] = ref_fk("users.id")


class Transfer(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "transfers"

    transfer_order_id: Mapped[int | None] = fk("transfer_orders.id", nullable=True)
    protected_sales: Mapped[int] = mapped_column(BigInteger, default=0)
    protected_margin: Mapped[int] = mapped_column(BigInteger, default=0)
    product_id: Mapped[int] = fk("products.id")
    from_branch_id: Mapped[int] = fk("branches.id")
    to_branch_id: Mapped[int] = fk("branches.id")
    batch_id: Mapped[int | None] = fk("batches.id", nullable=True)
    qty: Mapped[int] = mapped_column(Integer)
    status: Mapped[TransferStatus] = mapped_column(
        str_enum(TransferStatus), default=TransferStatus.PROPOSED
    )
    reason: Mapped[str] = mapped_column(String(64), default="rebalance")
    confirmed_at: Mapped[datetime | None]
