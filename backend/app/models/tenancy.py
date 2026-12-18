"""Tenants, users, branches and per-tenant settings."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin, str_enum
from app.models.enums import UserRole


class Tenant(Base, TimestampMixin):
    """A pharmacy business. RLS: a session sees only the tenant it is scoped to."""

    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(64), unique=True)


class User(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole))
    branch_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("branches.id", ondelete="SET NULL"), nullable=True
    )
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(default=True)


class Branch(Base, IdMixin, TenantMixin, TimestampMixin):
    __tablename__ = "branches"

    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(16))
    address: Mapped[str] = mapped_column(String(255), default="")
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)


DEFAULT_SERVICE_LEVELS: dict[str, float] = {
    "AX": 0.98, "AY": 0.97, "AZ": 0.95,
    "BX": 0.96, "BY": 0.95, "BZ": 0.93,
    "CX": 0.94, "CY": 0.92, "CZ": 0.90,
}  # fmt: skip


class TenantSettings(Base, TimestampMixin):
    """Owner-controlled knobs. Money in santim (1 ETB = 100 santim)."""

    __tablename__ = "tenant_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    weekly_budget: Mapped[int] = mapped_column(BigInteger, default=60_000_00)
    service_levels: Mapped[dict[str, Any]] = mapped_column(
        default=lambda: dict(DEFAULT_SERVICE_LEVELS)
    )
    autonomy_level: Mapped[int] = mapped_column(Integer, default=0)
    auto_order_value_limit: Mapped[int] = mapped_column(BigInteger, default=20_000_00)
    # A product whose planned buy (all branches together) is worth at least this goes
    # out for quotes instead of straight to the price-list supplier.
    rfq_value_limit: Mapped[int] = mapped_column(BigInteger, default=5_000_00)
    price_rise_approval_pct: Mapped[float] = mapped_column(Float, default=5.0)
    # A price this much below the best recent one needs approval (unit errors).
    price_drop_approval_pct: Mapped[float] = mapped_column(Float, default=35.0)
    counter_offer_threshold_pct: Mapped[float] = mapped_column(Float, default=5.0)
    counter_offer_max_rounds: Mapped[int] = mapped_column(Integer, default=2)
    holding_cost_rate_annual: Mapped[float] = mapped_column(Float, default=0.25)
    essential_weight: Mapped[float] = mapped_column(Float, default=1.5)
    min_sell_margin_days: Mapped[int] = mapped_column(Integer, default=30)
    review_period_days: Mapped[int] = mapped_column(Integer, default=7)
    forecast_horizon_days: Mapped[int] = mapped_column(Integer, default=28)
    transfer_handling_cost: Mapped[int] = mapped_column(BigInteger, default=50)  # per unit
    transfer_fixed_cost: Mapped[int] = mapped_column(BigInteger, default=40_00)  # per line
    min_shelf_life_accept_days: Mapped[int] = mapped_column(Integer, default=180)
    # Transfer orders (one per route): drop lines protecting less than this (santim)
    # unless they rescue expiring stock, and keep at most this many lines per route.
    transfer_min_protected: Mapped[int] = mapped_column(BigInteger, default=150_00)
    transfer_max_lines_per_route: Mapped[int] = mapped_column(Integer, default=25)
    # Sourcing and order timeouts.
    price_stale_days: Mapped[int] = mapped_column(Integer, default=45)
    rfq_response_hours: Mapped[int] = mapped_column(Integer, default=24)
    follow_up_after_hours: Mapped[int] = mapped_column(Integer, default=24)
    max_follow_ups: Mapped[int] = mapped_column(Integer, default=2)
    late_grace_days: Mapped[int] = mapped_column(Integer, default=1)
    # The address the agent sends from and suppliers reply to.
    mail_from: Mapped[str] = mapped_column(String(254), default="")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
