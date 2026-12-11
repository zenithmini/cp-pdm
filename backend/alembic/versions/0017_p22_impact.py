"""P22：設計變更影響分析

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-13 10:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0017'
down_revision = '0016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('change_requests') as b:
        b.add_column(sa.Column('impact_snapshot', sa.JSON(), nullable=True))
        b.add_column(sa.Column('impact_at', sa.DateTime(timezone=True), nullable=True))
    with op.batch_alter_table('transmittals') as b:
        b.add_column(sa.Column('ecn_id', sa.Integer(), nullable=True))
        b.create_index('ix_transmittals_ecn_id', ['ecn_id'])
        b.create_foreign_key('fk_transmittals_ecn_id', 'change_notices', ['ecn_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    with op.batch_alter_table('transmittals') as b:
        b.drop_constraint('fk_transmittals_ecn_id', type_='foreignkey')
        b.drop_index('ix_transmittals_ecn_id')
        b.drop_column('ecn_id')
    with op.batch_alter_table('change_requests') as b:
        b.drop_column('impact_at')
        b.drop_column('impact_snapshot')
