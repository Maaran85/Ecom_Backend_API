"""add_unified_auction_architecture

Revision ID: a8d95873f50f
Revises: m3h4i5j6k7l8
Create Date: 2026-10-31 19:35:34.345516

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a8d95873f50f'
down_revision: Union[str, Sequence[str], None] = 'm3h4i5j6k7l8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def create_enum_if_not_exists(enum_name: str, values: list):
    formatted_vals = ", ".join(f"'{v}'" for v in values)
    op.execute(
        f"DO $$ BEGIN "
        f"IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = '{enum_name}') THEN "
        f"CREATE TYPE {enum_name} AS ENUM ({formatted_vals}); "
        f"END IF; "
        f"END $$;"
    )


def upgrade() -> None:
    # 1. Idempotently create unified enums with distinct names
    create_enum_if_not_exists('unified_auction_type', ['PARTNER_TO_DEALER', 'DEALER_TO_CUSTOMER'])
    create_enum_if_not_exists('unified_auction_status', ['SCHEDULED', 'PUBLISHED', 'ACTIVE', 'CLOSED', 'CANCELLED'])
    create_enum_if_not_exists('unified_bidder_type', ['DEALER', 'CUSTOMER'])
    create_enum_if_not_exists('unified_bid_for_type', ['PERSONAL', 'BUSINESS'])
    create_enum_if_not_exists('unified_deposit_payment_status', ['FREE', 'PENDING', 'PAID', 'REFUNDED', 'FORFEITED'])
    create_enum_if_not_exists('unified_registration_status', ['PENDING', 'CONFIRMED', 'REJECTED', 'CANCELLED'])
    create_enum_if_not_exists('unified_bid_status', ['ACTIVE', 'OUTBID', 'ALLOCATED', 'LOST', 'CANCELLED'])
    create_enum_if_not_exists('unified_winner_payment_status', ['PENDING', 'PARTIALLY_PAID', 'PAID', 'DEFAULTED', 'CANCELLED'])

    # 2. Additive columns on existing core models
    # customer_users
    op.execute("ALTER TABLE customer_users ADD COLUMN IF NOT EXISTS is_business_profile BOOLEAN DEFAULT false;")
    op.execute("ALTER TABLE customer_users ADD COLUMN IF NOT EXISTS company_name VARCHAR(255);")
    op.execute("ALTER TABLE customer_users ADD COLUMN IF NOT EXISTS gst_number VARCHAR(15);")

    # addresses
    op.execute("ALTER TABLE addresses ADD COLUMN IF NOT EXISTS company_name VARCHAR(255);")
    op.execute("ALTER TABLE addresses ADD COLUMN IF NOT EXISTS gst_number VARCHAR(15);")

    # orders
    op.alter_column('orders', 'customer_id', existing_type=sa.Integer(), nullable=True)
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS buyer_dealer_id UUID;")
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS deposit_applied DOUBLE PRECISION DEFAULT 0.0;")
    op.execute("CREATE INDEX IF NOT EXISTS ix_orders_buyer_dealer_id ON orders (buyer_dealer_id);")
    op.execute(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_orders_buyer_dealer_id') THEN "
        "ALTER TABLE orders ADD CONSTRAINT fk_orders_buyer_dealer_id FOREIGN KEY (buyer_dealer_id) REFERENCES dealers (id); "
        "END IF; "
        "END $$;"
    )

    # 3. Create table: auctions
    op.create_table(
        'auctions',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('auction_type', postgresql.ENUM('PARTNER_TO_DEALER', 'DEALER_TO_CUSTOMER', name='unified_auction_type', create_type=False), nullable=False),
        sa.Column('creator_id', sa.Integer(), nullable=False),
        sa.Column('creator_role', sa.String(length=50), nullable=False),
        sa.Column('partner_id', sa.Integer(), nullable=True),
        sa.Column('dealer_id', sa.UUID(), nullable=True),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('terms_and_conditions', sa.Text(), nullable=True),
        sa.Column('product_id', sa.UUID(), nullable=False),
        sa.Column('hub_id', sa.Integer(), nullable=True),
        sa.Column('total_qty', sa.Integer(), nullable=False),
        sa.Column('min_bid_qty', sa.Integer(), server_default='1', nullable=False),
        sa.Column('mrp_per_unit', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('min_bid_price', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('bid_increment', sa.Numeric(precision=12, scale=2), server_default='10.00', nullable=False),
        sa.Column('current_highest_bid', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('deposit_enabled', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('deposit_amount', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('balance_payment_period_days', sa.Integer(), server_default='15', nullable=False),
        sa.Column('scheduled_start_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('scheduled_end_time', sa.DateTime(timezone=True), nullable=False),
        sa.Column('publication_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('status', postgresql.ENUM('SCHEDULED', 'PUBLISHED', 'ACTIVE', 'CLOSED', 'CANCELLED', name='unified_auction_status', create_type=False), server_default='SCHEDULED', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('total_qty > 0', name='ck_auctions_total_qty_pos'),
        sa.CheckConstraint('min_bid_qty > 0', name='ck_auctions_min_bid_qty_pos'),
        sa.CheckConstraint('min_bid_qty <= total_qty', name='ck_auctions_min_bid_qty_le_total'),
        sa.CheckConstraint('mrp_per_unit > 0', name='ck_auctions_mrp_pos'),
        sa.CheckConstraint('min_bid_price > 0', name='ck_auctions_min_bid_price_pos'),
        sa.CheckConstraint('bid_increment > 0', name='ck_auctions_bid_increment_pos'),
        sa.CheckConstraint('deposit_amount >= 0', name='ck_auctions_deposit_amount_nonneg'),
        sa.CheckConstraint('balance_payment_period_days > 0', name='ck_auctions_balance_period_pos'),
        sa.CheckConstraint('scheduled_start_time < scheduled_end_time', name='ck_auctions_scheduled_time_order'),
        sa.ForeignKeyConstraint(['creator_id'], ['users.id']),
        sa.ForeignKeyConstraint(['dealer_id'], ['dealers.id']),
        sa.ForeignKeyConstraint(['hub_id'], ['delivery_hubs.id']),
        sa.ForeignKeyConstraint(['partner_id'], ['partners.id']),
        sa.ForeignKeyConstraint(['product_id'], ['products.id']),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_auctions_id'), 'auctions', ['id'], unique=False)
    op.create_index(op.f('ix_auctions_auction_type'), 'auctions', ['auction_type'], unique=False)
    op.create_index(op.f('ix_auctions_creator_id'), 'auctions', ['creator_id'], unique=False)
    op.create_index(op.f('ix_auctions_dealer_id'), 'auctions', ['dealer_id'], unique=False)
    op.create_index(op.f('ix_auctions_hub_id'), 'auctions', ['hub_id'], unique=False)
    op.create_index(op.f('ix_auctions_partner_id'), 'auctions', ['partner_id'], unique=False)
    op.create_index(op.f('ix_auctions_product_id'), 'auctions', ['product_id'], unique=False)
    op.create_index(op.f('ix_auctions_status'), 'auctions', ['status'], unique=False)

    # 4. Create table: unified_auction_registrations
    op.create_table(
        'unified_auction_registrations',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('auction_id', sa.UUID(), nullable=False),
        sa.Column('bidder_type', postgresql.ENUM('DEALER', 'CUSTOMER', name='unified_bidder_type', create_type=False), nullable=False),
        sa.Column('bidder_user_id', sa.Integer(), nullable=True),
        sa.Column('customer_id', sa.Integer(), nullable=True),
        sa.Column('dealer_id', sa.UUID(), nullable=True),
        sa.Column('requested_qty', sa.Integer(), nullable=False),
        sa.Column('bid_for', postgresql.ENUM('PERSONAL', 'BUSINESS', name='unified_bid_for_type', create_type=False), nullable=True),
        sa.Column('company_name', sa.String(length=255), nullable=True),
        sa.Column('gst_number', sa.String(length=15), nullable=True),
        sa.Column('delivery_address_id', sa.Integer(), nullable=True),
        sa.Column('delivery_hub_id', sa.Integer(), nullable=True),
        sa.Column('deposit_amount', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('gst_amount', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('total_deposit_paid', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('deposit_status', postgresql.ENUM('FREE', 'PENDING', 'PAID', 'REFUNDED', 'FORFEITED', name='unified_deposit_payment_status', create_type=False), server_default='FREE', nullable=False),
        sa.Column('registration_status', postgresql.ENUM('PENDING', 'CONFIRMED', 'REJECTED', 'CANCELLED', name='unified_registration_status', create_type=False), server_default='CONFIRMED', nullable=False),
        sa.Column('payment_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('deposit_amount >= 0', name='ck_auction_reg_deposit_nonneg'),
        sa.CheckConstraint('gst_amount >= 0', name='ck_auction_reg_gst_nonneg'),
        sa.CheckConstraint('requested_qty > 0', name='ck_auction_reg_requested_qty_pos'),
        sa.CheckConstraint('total_deposit_paid >= 0', name='ck_auction_reg_total_deposit_nonneg'),
        sa.ForeignKeyConstraint(['auction_id'], ['auctions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['bidder_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['customer_id'], ['customer_users.id']),
        sa.ForeignKeyConstraint(['dealer_id'], ['dealers.id']),
        sa.ForeignKeyConstraint(['delivery_address_id'], ['addresses.id']),
        sa.ForeignKeyConstraint(['delivery_hub_id'], ['delivery_hubs.id']),
        sa.ForeignKeyConstraint(['payment_id'], ['payments.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('auction_id', 'customer_id', name='uq_unified_auction_reg_customer'),
        sa.UniqueConstraint('auction_id', 'dealer_id', name='uq_unified_auction_reg_dealer')
    )
    op.create_index(op.f('ix_unified_auction_registrations_id'), 'unified_auction_registrations', ['id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_auction_id'), 'unified_auction_registrations', ['auction_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_bidder_type'), 'unified_auction_registrations', ['bidder_type'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_bidder_user_id'), 'unified_auction_registrations', ['bidder_user_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_customer_id'), 'unified_auction_registrations', ['customer_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_dealer_id'), 'unified_auction_registrations', ['dealer_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_delivery_address_id'), 'unified_auction_registrations', ['delivery_address_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_delivery_hub_id'), 'unified_auction_registrations', ['delivery_hub_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_deposit_status'), 'unified_auction_registrations', ['deposit_status'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_payment_id'), 'unified_auction_registrations', ['payment_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_registrations_registration_status'), 'unified_auction_registrations', ['registration_status'], unique=False)

    # 5. Add columns to payments (after unified_auction_registrations is created)
    op.alter_column('payments', 'order_id', existing_type=sa.Integer(), nullable=True)
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS payment_purpose VARCHAR(50) DEFAULT 'ORDER_PAYMENT' NOT NULL;")
    op.execute("ALTER TABLE payments ADD COLUMN IF NOT EXISTS auction_registration_id UUID;")
    op.execute("CREATE INDEX IF NOT EXISTS ix_payments_auction_registration_id ON payments (auction_registration_id);")
    op.execute(
        "DO $$ BEGIN "
        "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_payments_auction_reg_id') THEN "
        "ALTER TABLE payments ADD CONSTRAINT fk_payments_auction_reg_id FOREIGN KEY (auction_registration_id) REFERENCES unified_auction_registrations (id) ON DELETE SET NULL; "
        "END IF; "
        "END $$;"
    )

    # 6. Create table: unified_auction_bids
    op.create_table(
        'unified_auction_bids',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('auction_id', sa.UUID(), nullable=False),
        sa.Column('registration_id', sa.UUID(), nullable=False),
        sa.Column('bidder_type', postgresql.ENUM('DEALER', 'CUSTOMER', name='unified_bidder_type', create_type=False), nullable=False),
        sa.Column('customer_id', sa.Integer(), nullable=True),
        sa.Column('dealer_id', sa.UUID(), nullable=True),
        sa.Column('bid_amount', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('bid_qty', sa.Integer(), nullable=False),
        sa.Column('allocated_qty', sa.Integer(), server_default='0', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
        sa.Column('is_winning', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('status', postgresql.ENUM('ACTIVE', 'OUTBID', 'ALLOCATED', 'LOST', 'CANCELLED', name='unified_bid_status', create_type=False), server_default='ACTIVE', nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('allocated_qty <= bid_qty', name='ck_auction_bids_allocated_le_bid'),
        sa.CheckConstraint('allocated_qty >= 0', name='ck_auction_bids_allocated_qty_nonneg'),
        sa.CheckConstraint('bid_amount > 0', name='ck_auction_bids_amount_pos'),
        sa.CheckConstraint('bid_qty > 0', name='ck_auction_bids_qty_pos'),
        sa.ForeignKeyConstraint(['auction_id'], ['auctions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['customer_id'], ['customer_users.id']),
        sa.ForeignKeyConstraint(['dealer_id'], ['dealers.id']),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id']),
        sa.ForeignKeyConstraint(['registration_id'], ['unified_auction_registrations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_unified_auction_bids_id'), 'unified_auction_bids', ['id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_auction_id'), 'unified_auction_bids', ['auction_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_bidder_type'), 'unified_auction_bids', ['bidder_type'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_customer_id'), 'unified_auction_bids', ['customer_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_dealer_id'), 'unified_auction_bids', ['dealer_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_is_active'), 'unified_auction_bids', ['is_active'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_is_winning'), 'unified_auction_bids', ['is_winning'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_order_id'), 'unified_auction_bids', ['order_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_registration_id'), 'unified_auction_bids', ['registration_id'], unique=False)
    op.create_index(op.f('ix_unified_auction_bids_status'), 'unified_auction_bids', ['status'], unique=False)

    # 7. Create table: auction_allocation_snapshots
    op.create_table(
        'auction_allocation_snapshots',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('auction_id', sa.UUID(), nullable=False),
        sa.Column('trigger_bid_id', sa.UUID(), nullable=True),
        sa.Column('trigger_event', sa.String(length=50), server_default='NEW_BID', nullable=False),
        sa.Column('total_available_qty', sa.Integer(), nullable=False),
        sa.Column('total_allocated_qty', sa.Integer(), nullable=False),
        sa.Column('allocation_data', sa.JSON(), nullable=False),
        sa.Column('is_final', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['auction_id'], ['auctions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['trigger_bid_id'], ['unified_auction_bids.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_auction_allocation_snapshots_id'), 'auction_allocation_snapshots', ['id'], unique=False)
    op.create_index(op.f('ix_auction_allocation_snapshots_auction_id'), 'auction_allocation_snapshots', ['auction_id'], unique=False)
    op.create_index(op.f('ix_auction_allocation_snapshots_trigger_bid_id'), 'auction_allocation_snapshots', ['trigger_bid_id'], unique=False)

    # 8. Create table: auction_winners
    op.create_table(
        'auction_winners',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('auction_id', sa.UUID(), nullable=False),
        sa.Column('bid_id', sa.UUID(), nullable=False),
        sa.Column('registration_id', sa.UUID(), nullable=False),
        sa.Column('bidder_type', postgresql.ENUM('DEALER', 'CUSTOMER', name='unified_bidder_type', create_type=False), nullable=False),
        sa.Column('customer_id', sa.Integer(), nullable=True),
        sa.Column('dealer_id', sa.UUID(), nullable=True),
        sa.Column('winning_bid_price', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('allocated_qty', sa.Integer(), nullable=False),
        sa.Column('total_payable', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('deposit_applied', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('balance_payable', sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column('balance_paid', sa.Numeric(precision=12, scale=2), server_default='0.00', nullable=False),
        sa.Column('balance_payment_deadline', sa.DateTime(timezone=True), nullable=False),
        sa.Column('order_id', sa.Integer(), nullable=True),
        sa.Column('payment_status', postgresql.ENUM('PENDING', 'PARTIALLY_PAID', 'PAID', 'DEFAULTED', 'CANCELLED', name='unified_winner_payment_status', create_type=False), server_default='PENDING', nullable=False),
        sa.Column('is_defaulted', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('deposit_forfeited', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('defaulted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('allocated_qty > 0', name='ck_auction_winners_allocated_qty_pos'),
        sa.CheckConstraint('balance_paid >= 0', name='ck_auction_winners_balance_paid_nonneg'),
        sa.CheckConstraint('balance_payable >= 0', name='ck_auction_winners_balance_payable_nonneg'),
        sa.CheckConstraint('deposit_applied >= 0', name='ck_auction_winners_deposit_applied_nonneg'),
        sa.CheckConstraint('total_payable > 0', name='ck_auction_winners_total_payable_pos'),
        sa.CheckConstraint('winning_bid_price > 0', name='ck_auction_winners_winning_price_pos'),
        sa.ForeignKeyConstraint(['auction_id'], ['auctions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['bid_id'], ['unified_auction_bids.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['customer_id'], ['customer_users.id']),
        sa.ForeignKeyConstraint(['dealer_id'], ['dealers.id']),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id']),
        sa.ForeignKeyConstraint(['registration_id'], ['unified_auction_registrations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_auction_winners_id'), 'auction_winners', ['id'], unique=False)
    op.create_index(op.f('ix_auction_winners_auction_id'), 'auction_winners', ['auction_id'], unique=False)
    op.create_index(op.f('ix_auction_winners_bid_id'), 'auction_winners', ['bid_id'], unique=False)
    op.create_index(op.f('ix_auction_winners_bidder_type'), 'auction_winners', ['bidder_type'], unique=False)
    op.create_index(op.f('ix_auction_winners_customer_id'), 'auction_winners', ['customer_id'], unique=False)
    op.create_index(op.f('ix_auction_winners_dealer_id'), 'auction_winners', ['dealer_id'], unique=False)
    op.create_index(op.f('ix_auction_winners_is_defaulted'), 'auction_winners', ['is_defaulted'], unique=False)
    op.create_index(op.f('ix_auction_winners_order_id'), 'auction_winners', ['order_id'], unique=False)
    op.create_index(op.f('ix_auction_winners_payment_status'), 'auction_winners', ['payment_status'], unique=False)
    op.create_index(op.f('ix_auction_winners_registration_id'), 'auction_winners', ['registration_id'], unique=False)


def downgrade() -> None:
    # Drop tables in reverse order of creation
    op.drop_table('auction_winners')
    op.drop_table('auction_allocation_snapshots')
    op.drop_table('unified_auction_bids')

    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_payments_auction_reg_id') THEN "
        "ALTER TABLE payments DROP CONSTRAINT fk_payments_auction_reg_id; "
        "END IF; "
        "END $$;"
    )
    op.execute("DROP INDEX IF EXISTS ix_payments_auction_registration_id;")
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS auction_registration_id;")
    op.execute("ALTER TABLE payments DROP COLUMN IF EXISTS payment_purpose;")
    op.alter_column('payments', 'order_id', existing_type=sa.Integer(), nullable=False)

    op.drop_table('unified_auction_registrations')
    op.drop_table('auctions')

    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_orders_buyer_dealer_id') THEN "
        "ALTER TABLE orders DROP CONSTRAINT fk_orders_buyer_dealer_id; "
        "END IF; "
        "END $$;"
    )
    op.execute("DROP INDEX IF EXISTS ix_orders_buyer_dealer_id;")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS deposit_applied;")
    op.execute("ALTER TABLE orders DROP COLUMN IF EXISTS buyer_dealer_id;")
    op.alter_column('orders', 'customer_id', existing_type=sa.Integer(), nullable=False)

    op.execute("ALTER TABLE addresses DROP COLUMN IF EXISTS gst_number;")
    op.execute("ALTER TABLE addresses DROP COLUMN IF EXISTS company_name;")

    op.execute("ALTER TABLE customer_users DROP COLUMN IF EXISTS gst_number;")
    op.execute("ALTER TABLE customer_users DROP COLUMN IF EXISTS company_name;")
    op.execute("ALTER TABLE customer_users DROP COLUMN IF EXISTS is_business_profile;")

    # Drop enums
    op.execute("DROP TYPE IF EXISTS unified_winner_payment_status;")
    op.execute("DROP TYPE IF EXISTS unified_bid_status;")
    op.execute("DROP TYPE IF EXISTS unified_registration_status;")
    op.execute("DROP TYPE IF EXISTS unified_deposit_payment_status;")
    op.execute("DROP TYPE IF EXISTS unified_bid_for_type;")
    op.execute("DROP TYPE IF EXISTS unified_bidder_type;")
    op.execute("DROP TYPE IF EXISTS unified_auction_status;")
    op.execute("DROP TYPE IF EXISTS unified_auction_type;")
