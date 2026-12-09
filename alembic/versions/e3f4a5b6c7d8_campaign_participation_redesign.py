"""campaign participation redesign

Revision ID: e3f4a5b6c7d8
Revises: d2e3f4a5b6c7
Create Date: 2026-12-09 08:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e3f4a5b6c7d8'
down_revision: Union[str, None] = 'd2e3f4a5b6c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    flash_cols = {c['name'] for c in inspector.get_columns('flash_sales')}
    op.alter_column(
        'flash_sales',
        'discount_percentage',
        existing_type=sa.Float(),
        nullable=True,
    )
    if 'status' not in flash_cols:
        op.add_column(
            'flash_sales',
            sa.Column('status', sa.String(length=20), server_default='SCHEDULED', nullable=False),
        )
    if 'created_by_user_id' not in flash_cols:
        op.add_column(
            'flash_sales',
            sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        )
        op.create_foreign_key(
            'fk_flash_sales_created_by_user_id',
            'flash_sales',
            'users',
            ['created_by_user_id'],
            ['id'],
            ondelete='SET NULL',
        )
    if 'partner_id' not in flash_cols:
        op.add_column(
            'flash_sales',
            sa.Column('partner_id', sa.Integer(), nullable=True),
        )
        op.create_index(op.f('ix_flash_sales_partner_id'), 'flash_sales', ['partner_id'], unique=False)
        op.create_foreign_key(
            'fk_flash_sales_partner_id',
            'flash_sales',
            'partners',
            ['partner_id'],
            ['id'],
            ondelete='SET NULL',
        )

    existing_tables = set(inspector.get_table_names())
    if 'campaign_participations' not in existing_tables:
        op.create_table(
            'campaign_participations',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('campaign_id', sa.Integer(), nullable=False),
            sa.Column('dealer_id', postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column('discount_percentage', sa.Float(), nullable=False),
            sa.Column('product_ids', sa.JSON(), nullable=True),
            sa.Column('status', sa.String(length=20), server_default='ACTIVE', nullable=False),
            sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(['campaign_id'], ['flash_sales.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['dealer_id'], ['dealers.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('campaign_id', 'dealer_id', name='uq_campaign_dealer_participation'),
        )
        op.create_index(op.f('ix_campaign_participations_id'), 'campaign_participations', ['id'], unique=False)
        op.create_index(op.f('ix_campaign_participations_campaign_id'), 'campaign_participations', ['campaign_id'], unique=False)
        op.create_index(op.f('ix_campaign_participations_dealer_id'), 'campaign_participations', ['dealer_id'], unique=False)

    # Migrate legacy dealer-owned flash_sales into campaign_participations
    op.execute(
        """
        UPDATE flash_sales
        SET status = CASE WHEN is_active = FALSE THEN 'CANCELLED' ELSE 'SCHEDULED' END
        """
    )
    op.execute(
        """
        INSERT INTO campaign_participations (campaign_id, dealer_id, discount_percentage, product_ids, status, joined_at)
        SELECT id, dealer_id, discount_percentage, COALESCE(product_ids, '[]'::json), 'ACTIVE', COALESCE(created_at, now())
        FROM flash_sales
        WHERE dealer_id IS NOT NULL AND discount_percentage IS NOT NULL
        ON CONFLICT (campaign_id, dealer_id) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_campaign_participations_dealer_id'), table_name='campaign_participations')
    op.drop_index(op.f('ix_campaign_participations_campaign_id'), table_name='campaign_participations')
    op.drop_index(op.f('ix_campaign_participations_id'), table_name='campaign_participations')
    op.drop_table('campaign_participations')

    op.drop_constraint('fk_flash_sales_partner_id', 'flash_sales', type_='foreignkey')
    op.drop_constraint('fk_flash_sales_created_by_user_id', 'flash_sales', type_='foreignkey')
    op.drop_index(op.f('ix_flash_sales_partner_id'), table_name='flash_sales')
    op.drop_column('flash_sales', 'partner_id')
    op.drop_column('flash_sales', 'created_by_user_id')
    op.drop_column('flash_sales', 'status')
    op.alter_column(
        'flash_sales',
        'discount_percentage',
        existing_type=sa.Float(),
        nullable=False,
    )
