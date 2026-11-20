"""harden_auction_payment_security

Revision ID: b9e0f1a2b3c4
Revises: a8d95873f50f
Create Date: 2026-10-31 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b9e0f1a2b3c4'
down_revision: Union[str, Sequence[str], None] = 'a8d95873f50f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add gateway_order_id and currency to payments
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS gateway_order_id VARCHAR;")
    op.execute("CREATE INDEX IF NOT EXISTS ix_payments_gateway_order_id ON payments (gateway_order_id);")
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS currency VARCHAR(10) DEFAULT 'INR';")

    # 2. Add event_id to payment_webhooks
    op.execute("ALTER TABLE payment_webhooks ADD COLUMN IF NOT EXISTS event_id VARCHAR;")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_payment_webhooks_event_id ON payment_webhooks (event_id);")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_payment_webhooks_event_id;")
    op.execute("ALTER TABLE payment_webhooks DROP COLUMN IF EXISTS event_id;")

    op.execute("DROP INDEX IF EXISTS ix_payments_gateway_order_id;")
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS currency;")
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS gateway_order_id;")
