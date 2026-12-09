"""Add GST breakdown columns to auction_winners

Revision ID: c1d2e3f4a5b6
Revises: b5c6d7e8f9a0
Create Date: 2026-12-09 06:10:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c1d2e3f4a5b6"
down_revision = "b5c6d7e8f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("auction_winners", sa.Column("taxable_amount", sa.Numeric(12, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("gst_rate", sa.Numeric(6, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("gst_amount", sa.Numeric(12, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("cgst_amount", sa.Numeric(12, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("sgst_amount", sa.Numeric(12, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("igst_amount", sa.Numeric(12, 2), nullable=True))
    op.add_column("auction_winners", sa.Column("is_inter_state", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("auction_winners", "is_inter_state")
    op.drop_column("auction_winners", "igst_amount")
    op.drop_column("auction_winners", "sgst_amount")
    op.drop_column("auction_winners", "cgst_amount")
    op.drop_column("auction_winners", "gst_amount")
    op.drop_column("auction_winners", "gst_rate")
    op.drop_column("auction_winners", "taxable_amount")
