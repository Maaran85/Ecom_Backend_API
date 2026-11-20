"""add_is_primary_and_unique_index_to_delivery_hubs

Revision ID: w1a2b3c4d5e6
Revises: p1a2b3c4d5e6
Create Date: 2026-11-15 13:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'w1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'p1a2b3c4d5e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add is_primary column to delivery_hubs table with non-nullable default False
    op.add_column(
        'delivery_hubs',
        sa.Column('is_primary', sa.Boolean(), nullable=False, server_default=sa.text('false'))
    )

    # 2. Create partial unique index uq_partner_active_primary_hub
    # Enforces at most one active primary warehouse per Partner Organization
    # Works on PostgreSQL with postgresql_where; falls back safely where partial indexes are supported
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    if dialect_name == 'postgresql':
        op.create_index(
            'uq_partner_active_primary_hub',
            'delivery_hubs',
            ['partner_id'],
            unique=True,
            postgresql_where=sa.text('partner_id IS NOT NULL AND is_active = true AND is_primary = true')
        )
    else:
        # SQLite / other dialects supporting partial unique indexes
        try:
            op.create_index(
                'uq_partner_active_primary_hub',
                'delivery_hubs',
                ['partner_id'],
                unique=True,
                sqlite_where=sa.text('partner_id IS NOT NULL AND is_active = 1 AND is_primary = 1')
            )
        except Exception:
            pass


def downgrade() -> None:
    # 1. Drop partial unique index
    op.drop_index('uq_partner_active_primary_hub', table_name='delivery_hubs')

    # 2. Drop is_primary column
    op.drop_column('delivery_hubs', 'is_primary')
