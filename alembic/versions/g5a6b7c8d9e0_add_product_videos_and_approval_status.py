"""add product videos and approval_status

Revision ID: g5a6b7c8d9e0
Revises: f4a5b6c7d8e9
Create Date: 2026-12-18 10:40:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'g5a6b7c8d9e0'
down_revision = 'f4a5b6c7d8e9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'products',
        sa.Column('approval_status', sa.String(), server_default='PENDING', nullable=False)
    )
    op.add_column(
        'products',
        sa.Column('videos', sa.JSON(), nullable=True)
    )
    # Backfill approval_status from existing is_approved and reject_reasons
    op.execute(
        "UPDATE products SET approval_status = 'APPROVED' WHERE is_approved = true"
    )
    op.execute(
        """
        UPDATE products
        SET approval_status = 'REJECTED'
        WHERE is_approved = false
          AND reject_reasons IS NOT NULL
          AND reject_reasons::text <> '[]'
          AND reject_reasons::text <> 'null'
        """
    )


def downgrade() -> None:
    op.drop_column('products', 'videos')
    op.drop_column('products', 'approval_status')
