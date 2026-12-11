"""P24：發行核准章

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-15 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0019'
down_revision = '0018'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('document_versions') as b:
        b.add_column(sa.Column('approval', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('document_versions') as b:
        b.drop_column('approval')
