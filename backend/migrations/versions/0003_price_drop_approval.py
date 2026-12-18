"""price-drop approval setting

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-19 14:40:00

A price far below the best recent one (default 35%) needs approval: that is the
per-tablet vs per-box unit error, and the cheapest way for a bad email to trigger an
order.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tenant_settings",
        sa.Column("price_drop_approval_pct", sa.Float(), nullable=False, server_default="35"),
    )


def downgrade() -> None:
    op.drop_column("tenant_settings", "price_drop_approval_pct")
