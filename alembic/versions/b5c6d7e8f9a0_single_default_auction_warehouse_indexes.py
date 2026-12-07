"""single_default_auction_warehouse_indexes

Revision ID: b5c6d7e8f9a0
Revises: a4b5c6d7e8f9
Create Date: 2026-12-01 17:10:00.000000
"""
from alembic import op


revision = "b5c6d7e8f9a0"
down_revision = "a4b5c6d7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Normalize any legacy duplicate primary flags per partner or dealer (non-destructive)
    op.execute(
        """
        WITH ranked_partner AS (
            SELECT id, ROW_NUMBER() OVER (PARTITION BY partner_id ORDER BY id ASC) AS rn
            FROM delivery_hubs
            WHERE partner_id IS NOT NULL AND is_primary = true AND is_active = true
        )
        UPDATE delivery_hubs
        SET is_primary = false
        WHERE id IN (SELECT id FROM ranked_partner WHERE rn > 1);
        """
    )
    op.execute(
        """
        WITH ranked_dealer AS (
            SELECT id, ROW_NUMBER() OVER (PARTITION BY dealer_id ORDER BY id ASC) AS rn
            FROM delivery_hubs
            WHERE dealer_id IS NOT NULL AND is_primary = true AND is_active = true
        )
        UPDATE delivery_hubs
        SET is_primary = false
        WHERE id IN (SELECT id FROM ranked_dealer WHERE rn > 1);
        """
    )

    # Enforce at most one active default warehouse per Partner and per Dealer
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_hubs_partner_default
        ON delivery_hubs (partner_id)
        WHERE partner_id IS NOT NULL AND is_primary = true AND is_active = true;
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_hubs_dealer_default
        ON delivery_hubs (dealer_id)
        WHERE dealer_id IS NOT NULL AND is_primary = true AND is_active = true;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_delivery_hubs_dealer_default;")
    op.execute("DROP INDEX IF EXISTS uq_delivery_hubs_partner_default;")
