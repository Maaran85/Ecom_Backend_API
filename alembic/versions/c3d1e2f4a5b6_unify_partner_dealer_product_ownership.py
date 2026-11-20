"""unify_partner_dealer_product_ownership

Revision ID: c3d1e2f4a5b6
Revises: b9e0f1a2b3c4
Create Date: 2026-11-14 18:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


# revision identifiers, used by Alembic.
revision: str = 'c3d1e2f4a5b6'
down_revision: Union[str, Sequence[str], None] = 'b9e0f1a2b3c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Make dealer_id nullable on products table
    op.alter_column(
        'products',
        'dealer_id',
        existing_type=UUID(as_uuid=True),
        nullable=True
    )

    # 2. Add partner_id column to products table
    op.add_column(
        'products',
        sa.Column('partner_id', sa.Integer(), nullable=True)
    )

    # 3. Create index on partner_id
    op.create_index(
        'ix_products_partner_id',
        'products',
        ['partner_id'],
        unique=False
    )

    # 4. Create foreign key relationship to partners.id
    op.create_foreign_key(
        'fk_products_partner_id_partners',
        'products',
        'partners',
        ['partner_id'],
        ['id']
    )

    # 5. Add exact single owner check constraint
    op.create_check_constraint(
        'ck_products_exact_single_owner',
        'products',
        '(dealer_id IS NOT NULL AND partner_id IS NULL) OR (dealer_id IS NULL AND partner_id IS NOT NULL)'
    )


def downgrade() -> None:
    # 1. Drop check constraint
    op.drop_constraint('ck_products_exact_single_owner', 'products', type_='check')

    # 2. Drop foreign key
    op.drop_constraint('fk_products_partner_id_partners', 'products', type_='foreignkey')

    # 3. Drop index
    op.drop_index('ix_products_partner_id', table_name='products')

    # 4. Drop partner_id column
    op.drop_column('products', 'partner_id')

    # 5. Revert dealer_id to NOT NULL
    op.alter_column(
        'products',
        'dealer_id',
        existing_type=UUID(as_uuid=True),
        nullable=False
    )
