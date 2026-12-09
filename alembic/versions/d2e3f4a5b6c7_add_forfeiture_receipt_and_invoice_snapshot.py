"""Add auction_forfeiture_receipts table and order_invoices.line_items_snapshot

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-12-09 07:05:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "d2e3f4a5b6c7"
down_revision = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    inv_cols = {c["name"] for c in insp.get_columns("order_invoices")}
    if "line_items_snapshot" not in inv_cols:
        op.add_column("order_invoices", sa.Column("line_items_snapshot", sa.JSON(), nullable=True))

    if not insp.has_table("auction_forfeiture_receipts"):
        op.create_table(
            "auction_forfeiture_receipts",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("receipt_number", sa.String(), nullable=False),
            sa.Column("winner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("auction_winners.id", ondelete="CASCADE"), nullable=False),
            sa.Column("auction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("auctions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("registration_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("unified_auction_registrations.id"), nullable=False),
            sa.Column("deposit_payment_id", sa.Integer(), sa.ForeignKey("payments.id"), nullable=True),
            sa.Column("deposit_transaction_id", sa.String(), nullable=True),
            sa.Column("deposit_payment_date", sa.DateTime(timezone=True), nullable=True),
            sa.Column("deposit_amount_received", sa.Numeric(12, 2), nullable=False),
            sa.Column("outstanding_balance_unpaid", sa.Numeric(12, 2), nullable=False),
            sa.Column("balance_payment_deadline", sa.DateTime(timezone=True), nullable=False),
            sa.Column("defaulted_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("forfeited_amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("forfeiture_status", sa.String(), nullable=False, server_default="FORFEITED"),
            sa.Column("winner_name", sa.String(), nullable=True),
            sa.Column("winner_identifier", sa.String(), nullable=True),
            sa.Column("auction_title", sa.String(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("winner_id", name="uq_auction_forfeiture_receipts_winner_id"),
            sa.UniqueConstraint("receipt_number", name="uq_auction_forfeiture_receipts_receipt_number"),
        )
        op.create_index("ix_auction_forfeiture_receipts_winner_id", "auction_forfeiture_receipts", ["winner_id"])
        op.create_index("ix_auction_forfeiture_receipts_auction_id", "auction_forfeiture_receipts", ["auction_id"])


def downgrade() -> None:
    op.drop_index("ix_auction_forfeiture_receipts_auction_id", table_name="auction_forfeiture_receipts")
    op.drop_index("ix_auction_forfeiture_receipts_winner_id", table_name="auction_forfeiture_receipts")
    op.drop_table("auction_forfeiture_receipts")
    op.drop_column("order_invoices", "line_items_snapshot")
