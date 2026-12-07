"""Widen recommendations.order_value so the largest order the catalogue allows fits.

order_value is unit_cost x order_qty. skus.unit_cost is NUMERIC(14,4) (below 1e10) and order_qty is
NUMERIC(14,3) (below 1e11), so the product stays below 1e21 and needs 22 integer digits. NUMERIC(16,2)
held only 14, and a single large pack size made every forecast run of the organization fail.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "recommendations",
        "order_value",
        type_=sa.Numeric(precision=24, scale=2),
        existing_type=sa.Numeric(precision=16, scale=2),
        existing_nullable=True,
    )


def downgrade() -> None:
    # Fails if a stored value no longer fits; such runs must be deleted or recomputed first.
    op.alter_column(
        "recommendations",
        "order_value",
        type_=sa.Numeric(precision=16, scale=2),
        existing_type=sa.Numeric(precision=24, scale=2),
        existing_nullable=True,
    )
