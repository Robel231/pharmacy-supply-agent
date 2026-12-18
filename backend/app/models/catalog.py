"""Products, stock batches, sales history and demand signals (calendar, weather)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin, fk, str_enum
from app.models.enums import BatchStatus, CalendarKind, WeatherSensitivity


class Product(Base, IdMixin, TenantMixin, TimestampMixin):
    """A sellable line. Quantities are counted in the product's `unit` (the unit sold
    at the till: a strip, a bottle, a vial). `pack_size` is the number of doses in one
    unit (e.g. 10 tablets per strip). Prices are santim per unit."""

    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("tenant_id", "sku"),)

    sku: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    generic_name: Mapped[str] = mapped_column(String(200), index=True)
    strength: Mapped[str] = mapped_column(String(64))
    form: Mapped[str] = mapped_column(String(64))
    unit: Mapped[str] = mapped_column(String(32))
    pack_size: Mapped[int] = mapped_column(Integer)
    rxcui: Mapped[str | None] = mapped_column(String(16), nullable=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    is_controlled: Mapped[bool] = mapped_column(default=False)
    is_essential: Mapped[bool] = mapped_column(default=False)
    weather_sensitivity: Mapped[WeatherSensitivity] = mapped_column(
        str_enum(WeatherSensitivity), default=WeatherSensitivity.NONE
    )
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    unit_price: Mapped[int] = mapped_column(BigInteger)
    shelf_life_days: Mapped[int] = mapped_column(Integer, default=730)
    is_active: Mapped[bool] = mapped_column(default=True)


class ProductAlias(Base, IdMixin, TenantMixin, TimestampMixin):
    """Other names a product goes by (brands, supplier and POS spellings)."""

    __tablename__ = "product_aliases"
    __table_args__ = (UniqueConstraint("tenant_id", "alias"),)

    product_id: Mapped[int] = fk("products.id")
    alias: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(32), default="seed")


class Batch(Base, IdMixin, TenantMixin, TimestampMixin):
    """A lot of one product held at one branch. Sold first-expiry-first-out."""

    __tablename__ = "batches"
    __table_args__ = (Index("ix_batches_product_branch", "product_id", "branch_id"),)

    product_id: Mapped[int] = fk("products.id")
    branch_id: Mapped[int] = fk("branches.id")
    supplier_id: Mapped[int | None] = fk("suppliers.id", nullable=True)
    lot_number: Mapped[str] = mapped_column(String(64), index=True)
    expiry_date: Mapped[date] = mapped_column(Date)
    qty: Mapped[int] = mapped_column(Integer)
    unit_cost: Mapped[int] = mapped_column(BigInteger)
    received_at: Mapped[datetime]
    status: Mapped[BatchStatus] = mapped_column(
        str_enum(BatchStatus), default=BatchStatus.AVAILABLE, index=True
    )


class Sale(Base, IdMixin, TenantMixin):
    """Daily sales per product and branch. `demand` is the true (uncensored) demand,
    known only in generated history; `stocked_out` marks days the shelf ran empty, so
    the forecaster can treat those days' sales as a lower bound, not as demand."""

    __tablename__ = "sales"
    __table_args__ = (
        UniqueConstraint("product_id", "branch_id", "day"),
        Index("ix_sales_tenant_day", "tenant_id", "day"),
    )

    product_id: Mapped[int] = fk("products.id", index=False)
    branch_id: Mapped[int] = fk("branches.id")
    day: Mapped[date] = mapped_column(Date)
    units: Mapped[int] = mapped_column(Integer)
    demand: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stocked_out: Mapped[bool] = mapped_column(default=False)
    revenue: Mapped[int] = mapped_column(BigInteger, default=0)


class CalendarEvent(Base, IdMixin, TenantMixin, TimestampMixin):
    """Holidays, fasting periods, seasons and local events (inclusive date range)."""

    __tablename__ = "calendar_events"

    kind: Mapped[CalendarKind] = mapped_column(str_enum(CalendarKind))
    name: Mapped[str] = mapped_column(String(120))
    start_date: Mapped[date] = mapped_column(Date, index=True)
    end_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(32), default="seed")
    notes: Mapped[str] = mapped_column(Text, default="")


class WeatherDaily(Base, IdMixin, TenantMixin):
    """Observed or forecast daily weather per branch."""

    __tablename__ = "weather_daily"
    __table_args__ = (UniqueConstraint("branch_id", "day"),)

    branch_id: Mapped[int] = fk("branches.id")
    day: Mapped[date] = mapped_column(Date)
    temp_max_c: Mapped[float] = mapped_column(Float)
    temp_min_c: Mapped[float] = mapped_column(Float)
    precip_mm: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32), default="synthetic")
