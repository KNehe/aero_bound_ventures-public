"""Track the payment and refund request on bookings

Revision ID: 20261223refund
Revises: 20260718base
Create Date: 2026-12-23 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261223refund"
down_revision: Union[str, Sequence[str], None] = "20260718base"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the provider payment order ID and refund request time."""
    op.add_column("booking", sa.Column("payment_order_id", sa.String(), nullable=True))
    op.add_column(
        "booking",
        sa.Column("refund_requested_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Drop the payment order ID and refund request time."""
    op.drop_column("booking", "refund_requested_at")
    op.drop_column("booking", "payment_order_id")
