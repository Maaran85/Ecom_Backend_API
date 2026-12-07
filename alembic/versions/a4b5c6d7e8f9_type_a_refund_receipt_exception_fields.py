"""type_a_refund_receipt_exception_fields

Revision ID: a4b5c6d7e8f9
Revises: z3a4b5c6d7e8
Create Date: 2026-12-01 16:33:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = "a4b5c6d7e8f9"
down_revision = "z3a4b5c6d7e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Extend unified_deposit_payment_status enum safely
    op.execute("ALTER TYPE unified_deposit_payment_status ADD VALUE IF NOT EXISTS 'REFUND_PENDING';")
    op.execute("ALTER TYPE unified_deposit_payment_status ADD VALUE IF NOT EXISTS 'REFUND_FAILED';")

    # 2. Add closed_at to auctions
    op.execute("ALTER TABLE auctions ADD COLUMN IF NOT EXISTS closed_at TIMESTAMPTZ NULL;")

    # 3. Add receipt discrepancy & delivery exception columns to shipments
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS ordered_qty INTEGER NOT NULL DEFAULT 0;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS rejected_qty INTEGER NOT NULL DEFAULT 0;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS missing_qty INTEGER NOT NULL DEFAULT 0;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS discrepancy_notes TEXT NULL;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS exception_type VARCHAR(40) NULL;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS responsible_party VARCHAR(30) NULL;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS exception_reason TEXT NULL;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS exception_evidence TEXT NULL;")
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS exception_recorded_at TIMESTAMPTZ NULL;")
    op.execute(
        "ALTER TABLE shipments ADD COLUMN IF NOT EXISTS exception_recorded_by INTEGER NULL "
        "REFERENCES users(id) ON DELETE SET NULL;"
    )
    op.execute("ALTER TABLE shipments ADD COLUMN IF NOT EXISTS forfeiture_applied BOOLEAN NOT NULL DEFAULT FALSE;")


def downgrade() -> None:
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS forfeiture_applied;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS exception_recorded_by;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS exception_recorded_at;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS exception_evidence;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS exception_reason;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS responsible_party;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS exception_type;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS discrepancy_notes;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS missing_qty;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS rejected_qty;")
    op.execute("ALTER TABLE shipments DROP COLUMN IF EXISTS ordered_qty;")
    op.execute("ALTER TABLE auctions DROP COLUMN IF EXISTS closed_at;")
