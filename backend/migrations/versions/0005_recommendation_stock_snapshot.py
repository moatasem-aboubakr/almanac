"""Store the stock position each recommendation was sized from.

on_hand and on_order were read from the live catalogue when a recommendation was shown, so after a
catalogue upload the explanation and the purchase list mixed new stock with the run's order. Rows of
earlier runs stay NULL: their stock position was not recorded.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("on_hand", "on_order")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column("recommendations", sa.Column(column, sa.Numeric(precision=14, scale=3), nullable=True))


def downgrade() -> None:
    for column in COLUMNS:
        op.drop_column("recommendations", column)
