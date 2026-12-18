"""Stored plan runs: what the optimiser decided on a day, with its reasons and curve."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import BigInteger, Date, Float, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TenantMixin, TimestampMixin


class PlanRun(Base, IdMixin, TenantMixin, TimestampMixin):
    """One solve of the buying plan. `kind` is morning (the daily job), replan (missing
    lines of a short or late order) or what_if (a budget the owner tried). Money in
    santim. `needs` is what the plan would spend with unlimited cash.

    The JSON columns keep the solver's output as it was (lines with their "why",
    transfers, unfunded lines, the marginal value curve), so the API and the chat
    agent explain a decision from what the solver actually returned, not a re-run."""

    __tablename__ = "plan_runs"
    __table_args__ = (Index("ix_plan_runs_tenant_date", "tenant_id", "plan_date"),)

    kind: Mapped[str] = mapped_column(String(16), default="morning")
    plan_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(16))
    weekly_budget: Mapped[int] = mapped_column(BigInteger)
    committed: Mapped[int] = mapped_column(BigInteger, default=0)  # already spent this week
    budget: Mapped[int] = mapped_column(BigInteger)  # cash the solve could use
    spend: Mapped[int] = mapped_column(BigInteger)
    needs: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    protected_sales: Mapped[int] = mapped_column(BigInteger)
    protected_margin: Mapped[int] = mapped_column(BigInteger)
    objective: Mapped[int] = mapped_column(BigInteger, default=0)
    solve_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)
    lines: Mapped[list[Any]] = mapped_column(default=list)
    transfers: Mapped[list[Any]] = mapped_column(default=list)
    deferred: Mapped[list[Any]] = mapped_column(default=list)
    curve: Mapped[list[Any]] = mapped_column(default=list)
    briefings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    notes: Mapped[str] = mapped_column(Text, default="")
    parent_po_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
