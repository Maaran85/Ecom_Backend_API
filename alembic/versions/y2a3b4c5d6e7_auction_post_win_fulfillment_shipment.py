"""auction_post_win_fulfillment_shipment

Revision ID: y2a3b4c5d6e7
Revises: w1a2b3c4d5e6
Create Date: 2026-12-01 11:20:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "y2a3b4c5d6e7"
down_revision = "w1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Extend native PostgreSQL enums safely outside transaction
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE paymentstatus ADD VALUE IF NOT EXISTS 'refund_pending'")
        op.execute("ALTER TYPE paymentstatus ADD VALUE IF NOT EXISTS 'REFUND_PENDING'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'ready_for_dispatch'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'READY_FOR_DISPATCH'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'in_transit'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'IN_TRANSIT'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'completed'")
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'COMPLETED'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'AUCTION_WON'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'BALANCE_PAYMENT_PENDING'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'BALANCE_PAYMENT_CONFIRMED'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'NEW_DEALER_ORDER'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'NEW_CUSTOMER_ORDER'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'SHIPMENT_DISPATCHED'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'SHIPMENT_IN_TRANSIT'")
        op.execute("ALTER TYPE notificationtype ADD VALUE IF NOT EXISTS 'DELIVERY_FAILED'")

    # 2. Payments: auction_winner_id, verification_status, refund_transaction_id, refund_status
    op.add_column("payments", sa.Column("auction_winner_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("payments", sa.Column("verification_status", sa.String(length=30), nullable=True))
    op.add_column("payments", sa.Column("refund_transaction_id", sa.String(length=100), nullable=True))
    op.add_column("payments", sa.Column("refund_status", sa.String(length=30), nullable=True))
    op.create_index("ix_payments_auction_winner_id", "payments", ["auction_winner_id"])
    op.create_index("ix_payments_refund_transaction_id", "payments", ["refund_transaction_id"])
    op.create_foreign_key(
        "fk_payments_auction_winner_id", "payments", "auction_winners", ["auction_winner_id"], ["id"], ondelete="SET NULL"
    )

    # 3. OrderInvoices: nullable dealer_id, partner_id, tax breakdown columns
    op.alter_column("order_invoices", "dealer_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)
    op.add_column("order_invoices", sa.Column("partner_id", sa.Integer(), nullable=True))
    op.add_column("order_invoices", sa.Column("taxable_amount", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("order_invoices", sa.Column("cgst_amount", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("order_invoices", sa.Column("sgst_amount", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("order_invoices", sa.Column("igst_amount", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("order_invoices", sa.Column("total_tax", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("order_invoices", sa.Column("pdf_url", sa.String(), nullable=True))
    op.create_index("ix_order_invoices_partner_id", "order_invoices", ["partner_id"])
    op.create_foreign_key("fk_order_invoices_partner_id", "order_invoices", "partners", ["partner_id"], ["id"])

    # 4. Orders: auction_id, auction_winner_id, partner_id, delivery_hub_id
    op.add_column("orders", sa.Column("auction_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("orders", sa.Column("auction_winner_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("orders", sa.Column("partner_id", sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("delivery_hub_id", sa.Integer(), nullable=True))
    op.create_index("ix_orders_auction_id", "orders", ["auction_id"])
    op.create_index("ix_orders_auction_winner_id", "orders", ["auction_winner_id"])
    op.create_index("ix_orders_partner_id", "orders", ["partner_id"])
    op.create_index("ix_orders_delivery_hub_id", "orders", ["delivery_hub_id"])
    op.create_foreign_key("fk_orders_auction_id", "orders", "auctions", ["auction_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_orders_auction_winner_id", "orders", "auction_winners", ["auction_winner_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_orders_partner_id", "orders", "partners", ["partner_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_orders_delivery_hub_id", "orders", "delivery_hubs", ["delivery_hub_id"], ["id"], ondelete="SET NULL")

    # 5. Shipments & ShipmentTrackingEvents
    op.create_table(
        "shipments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("order_item_id", sa.Integer(), sa.ForeignKey("order_items.id", ondelete="SET NULL"), nullable=True),
        sa.Column("seller_type", sa.String(length=20), nullable=False, server_default="DEALER"),
        sa.Column("partner_id", sa.Integer(), sa.ForeignKey("partners.id", ondelete="SET NULL"), nullable=True),
        sa.Column("dealer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("dealers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("destination_hub_id", sa.Integer(), sa.ForeignKey("delivery_hubs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("courier_provider", sa.String(length=50), nullable=False, server_default="MANUAL"),
        sa.Column("courier_name", sa.String(length=120), nullable=True),
        sa.Column("awb_number", sa.String(length=120), nullable=True),
        sa.Column("tracking_url", sa.String(length=500), nullable=True),
        sa.Column("label_url", sa.String(length=500), nullable=True),
        sa.Column("shipment_status", sa.String(length=40), nullable=False, server_default="PENDING_FULFILLMENT"),
        sa.Column("weight_kg", sa.Float(), nullable=True),
        sa.Column("dimensions", sa.String(length=100), nullable=True),
        sa.Column("package_notes", sa.String(length=500), nullable=True),
        sa.Column("shipping_charge", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("estimated_delivery", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("receipt_confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("receipt_confirmed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("received_qty", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_shipments_order_id", "shipments", ["order_id"])
    op.create_index("ix_shipments_order_item_id", "shipments", ["order_item_id"])
    op.create_index("ix_shipments_partner_id", "shipments", ["partner_id"])
    op.create_index("ix_shipments_dealer_id", "shipments", ["dealer_id"])
    op.create_index("ix_shipments_awb_number", "shipments", ["awb_number"])
    op.create_index("ix_shipments_status", "shipments", ["shipment_status"])

    op.create_table(
        "shipment_tracking_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("shipment_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("shipments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("event_location", sa.String(length=255), nullable=True),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column("event_source", sa.String(length=40), nullable=False, server_default="SYSTEM"),
        sa.Column("external_event_id", sa.String(length=120), unique=True, nullable=True),
        sa.Column("event_timestamp", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_shipment_tracking_events_shipment_id", "shipment_tracking_events", ["shipment_id"])
    op.create_index("ix_shipment_tracking_events_status", "shipment_tracking_events", ["status"])


def downgrade() -> None:
    op.drop_table("shipment_tracking_events")
    op.drop_table("shipments")
    op.drop_constraint("fk_orders_delivery_hub_id", "orders", type_="foreignkey")
    op.drop_constraint("fk_orders_partner_id", "orders", type_="foreignkey")
    op.drop_constraint("fk_orders_auction_winner_id", "orders", type_="foreignkey")
    op.drop_constraint("fk_orders_auction_id", "orders", type_="foreignkey")
    op.drop_column("orders", "delivery_hub_id")
    op.drop_column("orders", "partner_id")
    op.drop_column("orders", "auction_winner_id")
    op.drop_column("orders", "auction_id")
    op.drop_constraint("fk_order_invoices_partner_id", "order_invoices", type_="foreignkey")
    op.drop_column("order_invoices", "pdf_url")
    op.drop_column("order_invoices", "total_tax")
    op.drop_column("order_invoices", "igst_amount")
    op.drop_column("order_invoices", "sgst_amount")
    op.drop_column("order_invoices", "cgst_amount")
    op.drop_column("order_invoices", "taxable_amount")
    op.drop_column("order_invoices", "partner_id")
    op.drop_constraint("fk_payments_auction_winner_id", "payments", type_="foreignkey")
    op.drop_column("payments", "refund_status")
    op.drop_column("payments", "refund_transaction_id")
    op.drop_column("payments", "verification_status")
    op.drop_column("payments", "auction_winner_id")
