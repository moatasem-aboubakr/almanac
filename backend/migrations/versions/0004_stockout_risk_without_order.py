"""Store the stockout risk without a new order and before replenishment can arrive.

Expand-then-contract: the columns keep their server default of 0, so the previous release, which does not
know them, can still insert recommendations while this migration is applied ahead of the new image or
after an image-only rollback. A later release may drop the default once no older image can run.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ("stockout_probability_without_order", "stockout_probability_before_arrival")


def upgrade() -> None:
    for column in COLUMNS:
        op.add_column("recommendations", sa.Column(column, sa.Float(), nullable=False, server_default="0"))


def downgrade() -> None:
    for column in COLUMNS:
        op.drop_column("recommendations", column)
