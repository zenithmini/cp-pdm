"""P41：標準件與共用件推薦

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-14 18:00:00
"""

import sqlalchemy as sa

from alembic import op

revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None

TABLES = ('items', 'purchased_parts')


def upgrade() -> None:
    for t in TABLES:
        with op.batch_alter_table(t) as b:
            b.add_column(sa.Column('preference', sa.String(16), nullable=False, server_default='normal'))
            b.add_column(sa.Column('preference_note', sa.Text(), nullable=False, server_default=''))
            b.add_column(sa.Column('alt_number', sa.String(40), nullable=False, server_default=''))
            b.create_index(f'ix_{t}_preference', ['preference'])
    op.create_table(
        'reuse_pairs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('a_kind', sa.String(8), nullable=False),
        sa.Column('a_id', sa.Integer(), nullable=False),
        sa.Column('b_kind', sa.String(8), nullable=False),
        sa.Column('b_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('keep_kind', sa.String(8), nullable=False, server_default=''),
        sa.Column('keep_id', sa.Integer(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('a_kind', 'a_id', 'b_kind', 'b_id', name='uq_reuse_pairs'),
    )
    op.create_index('ix_reuse_pairs_status', 'reuse_pairs', ['status'])


def downgrade() -> None:
    op.drop_index('ix_reuse_pairs_status', table_name='reuse_pairs')
    op.drop_table('reuse_pairs')
    for t in TABLES:
        with op.batch_alter_table(t) as b:
            b.drop_index(f'ix_{t}_preference')
            b.drop_column('alt_number')
            b.drop_column('preference_note')
            b.drop_column('preference')
