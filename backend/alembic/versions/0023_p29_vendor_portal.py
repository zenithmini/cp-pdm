"""P29：發圖單廠商入口（專屬連結、簽收、線上回覆）

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-12 20:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('transmittals') as b:
        b.add_column(sa.Column('portal_token', sa.String(32), nullable=True))
        b.add_column(sa.Column('portal_expires_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('portal_sent_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('portal_opened_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column('acknowledged_name', sa.String(100), nullable=False, server_default=''))
        b.add_column(sa.Column('reply_source', sa.String(16), nullable=False, server_default='internal'))
        b.add_column(sa.Column('reply_name', sa.String(100), nullable=False, server_default=''))
        b.create_unique_constraint('uq_transmittals_portal_token', ['portal_token'])


def downgrade() -> None:
    with op.batch_alter_table('transmittals') as b:
        b.drop_constraint('uq_transmittals_portal_token', type_='unique')
        for c in ('reply_name', 'reply_source', 'acknowledged_name', 'acknowledged_at', 'portal_opened_at',
                  'portal_sent_at', 'portal_expires_at', 'portal_token'):
            b.drop_column(c)
