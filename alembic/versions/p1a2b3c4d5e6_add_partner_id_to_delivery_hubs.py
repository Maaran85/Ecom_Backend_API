"""add_partner_id_to_delivery_hubs

Revision ID: p1a2b3c4d5e6
Revises: c3d1e2f4a5b6
Create Date: 2026-11-15 11:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'p1a2b3c4d5e6'
down_revision: Union[str, Sequence[str], None] = 'c3d1e2f4a5b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add partner_id column to delivery_hubs table
    op.add_column(
        'delivery_hubs',
        sa.Column('partner_id', sa.Integer(), nullable=True)
    )

    # 2. Create index on partner_id
    op.create_index(
        'ix_delivery_hubs_partner_id',
        'delivery_hubs',
        ['partner_id'],
        unique=False
    )

    # 3. Create foreign key relationship to partners.id
    op.create_foreign_key(
        'fk_delivery_hubs_partner_id_partners',
        'delivery_hubs',
        'partners',
        ['partner_id'],
        ['id'],
        ondelete='SET NULL'
    )


def downgrade() -> None:
    op.drop_constraint('fk_delivery_hubs_partner_id_partners', 'delivery_hubs', type_='foreignkey')
    op.drop_index('ix_delivery_hubs_partner_id', table_name='delivery_hubs')
    op.drop_column('delivery_hubs', 'partner_id')
