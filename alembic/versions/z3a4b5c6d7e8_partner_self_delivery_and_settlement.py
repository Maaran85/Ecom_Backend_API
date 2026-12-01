"""partner_self_delivery_and_settlement

Revision ID: z3a4b5c6d7e8
Revises: y2a3b4c5d6e7
Create Date: 2026-12-01 11:50:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "z3a4b5c6d7e8"
down_revision = "y2a3b4c5d6e7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    ship_cols = [c["name"] for c in insp.get_columns("shipments")]
    if "delivery_method" not in ship_cols:
        op.add_column(
            "shipments",
            sa.Column("delivery_method", sa.String(length=40), nullable=False, server_default="COURIER"),
        )
    if "dispatched_by" not in ship_cols:
        op.add_column(
            "shipments",
            sa.Column("dispatched_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        )

    if not insp.has_table("partner_settlements"):
        op.create_table(
            "partner_settlements",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("settlement_number", sa.String(length=40), unique=True, nullable=False),
            sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("auction_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("auctions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("partner_id", sa.Integer(), sa.ForeignKey("partners.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("dealer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("dealers.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("shipment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("shipments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("ordered_qty", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("accepted_qty", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("gross_order_amount", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("platform_commission", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("platform_fees", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("fee_gst", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("total_deductions", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("net_settlement_amount", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("eligibility_status", sa.String(length=30), nullable=False, server_default="PENDING_RECEIPT"),
            sa.Column("receipt_confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("receipt_confirmed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("payment_reference", sa.String(length=120), nullable=True),
            sa.Column("payment_notes", sa.String(length=500), nullable=True),
            sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("paid_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("calculation_snapshot", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("order_id", name="uq_partner_settlement_order_id"),
        )
        op.create_index("ix_partner_settlements_settlement_number", "partner_settlements", ["settlement_number"])
        op.create_index("ix_partner_settlements_order_id", "partner_settlements", ["order_id"])
        op.create_index("ix_partner_settlements_partner_id", "partner_settlements", ["partner_id"])
        op.create_index("ix_partner_settlements_dealer_id", "partner_settlements", ["dealer_id"])
        op.create_index("ix_partner_settlements_eligibility_status", "partner_settlements", ["eligibility_status"])


def downgrade() -> None:
    op.drop_table("partner_settlements")
    op.drop_column("shipments", "dispatched_by")
    op.drop_column("shipments", "delivery_method")
