"""sync dealer user partner_id and index

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
Create Date: 2026-12-09 08:58:00.000000

"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import inspect

# revision identifiers, used by Alembic.
revision: str = 'f4a5b6c7d8e9'
down_revision: Union[str, None] = 'e3f4a5b6c7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)

    dealer_indexes = {idx['name'] for idx in inspector.get_indexes('dealers')}
    if 'ix_dealers_partner_id' not in dealer_indexes:
        op.create_index('ix_dealers_partner_id', 'dealers', ['partner_id'], unique=False)

    # Sync users.partner_id from dealers.partner_id ONLY where dealer already has a partner_id
    # and user.partner_id was left NULL by legacy onboarding. Legacy NULL dealers remain NULL.
    op.execute(
        """
        UPDATE users u
        SET partner_id = d.partner_id
        FROM dealers d
        WHERE (u.id = d.user_id OR u.dealer_id = d.id)
          AND d.partner_id IS NOT NULL
          AND u.partner_id IS NULL
          AND d.is_deleted = FALSE
        """
    )


def downgrade() -> None:
    op.drop_index('ix_dealers_partner_id', table_name='dealers')
